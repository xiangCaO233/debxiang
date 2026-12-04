"""One serialized polling/build/signing transaction on a persistent runner."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import tempfile
from build import deb_version, package_version
from common import run
from discover import DISCOVERERS
from repository import make_repository, prune_packages
from nas_publish import validate_destination

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {"uv": ["uv"], "zig": ["zig", "zig-stable"], "ghostty": ["ghostty"], "chatgpt": ["chatgpt"], "codex-cli": ["codex-cli"], "clash-verge": ["clash-verge"], "llvm-mingw": ["llvm-mingw"], "antigravity": ["antigravity"], "antigravity-cli": ["antigravity-cli"], "antigravity-ide": ["antigravity-ide"], "sunshine": ["sunshine"], "sunshine-sid": ["sunshine"]}


def maintain(state, site, engine):
    # 配置 NAS 时必须先验证挂载，防止断线后把公开软件源写到本机空目录。
    nas_root = os.environ.get("DEBXIANG_NAS_ROOT")
    if nas_root:
        validate_destination(Path(nas_root), Path(os.environ["DEBXIANG_NAS_MOUNT"]))
    state.mkdir(parents=True, exist_ok=True)
    with (state / "maintain.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        plan, failures = {}, []
        for name, fetch in DISCOVERERS.items():
            try:
                plan[name] = fetch()
            except Exception as error:
                failures.append(f"{name} discovery: {error}")
                print(failures[-1], flush=True)
        completed = []
        manifest_file = state / "manifest.json"
        previous = json.loads(manifest_file.read_text()) if manifest_file.exists() else {}
        for name, data in list(plan.items()):
            old = previous.get(name, {})
            if (old.get("deb_version") == package_version(data, name) and old.get("sha256")
                    and data.get("sha256") and old["sha256"] != data["sha256"]):
                failures.append(f"{name}: upstream changed the checksum without changing the version")
                print(failures[-1], flush=True)
                del plan[name]
        pending = [name for name, data in plan.items()
                   if previous.get(name, {}).get("deb_version") != package_version(data, name)
                   or not all((state / "pool" / f"{pkg}_{package_version(data, name)}_amd64.deb").is_file()
                              for pkg in PACKAGES[name])]
        print("Pending components:", ", ".join(pending) or "none", flush=True)
        # NAS 切换使用独立完成标记，旧 Pages 发布记录不能跳过首次迁移或失败重试。
        deployed = state / ("deployed-nas-manifest.sha256" if nas_root else "deployed-manifest.sha256")
        if (os.environ.get("GITHUB_OUTPUT") and not pending and not failures
                and manifest_file.exists() and deployed.exists()
                and (not nas_root or (Path(nas_root) / "manifest.json").is_file()
                     and (Path(nas_root) / "manifest.json").read_bytes() == manifest_file.read_bytes())
                and hashlib.sha256(manifest_file.read_bytes()).hexdigest() == deployed.read_text().strip()):
            with open(os.environ["GITHUB_OUTPUT"], "a") as output_file:
                output_file.write("failures_count=0\nchanged=false\n")
            print("No upstream changes since the last successful deployment", flush=True)
            return []
        with tempfile.TemporaryDirectory(prefix="transaction-", dir=state) as temporary:
            transaction = Path(temporary)
            (transaction / "plan.json").write_text(json.dumps(plan, indent=2))
            output = transaction / "packages"
            output.mkdir()
            if pending:
                if shutil.disk_usage(state).free < 6 * 1024**3:
                    raise RuntimeError("At least 6 GiB free disk space required before building")
                run(engine, "build", "--pull", "-t", "localhost/debxiang-builder:trixie", ROOT)
                downloads = state / "downloads"
                downloads.mkdir(exist_ok=True)
                for component in pending:
                    try:
                        args = [engine, "run", "--rm"]
                        if engine == "podman":
                            args += ["--userns=keep-id"]
                        else:
                            args += ["--user", f"{os.getuid()}:{os.getgid()}"]
                        cpu_count = max(1, int(run("nproc", capture_output=True, text=True).stdout) * 60 // 100)
                        args += ["--cpus", str(cpu_count), "-v", f"{ROOT}:/work:ro", "-v", f"{transaction}:/transaction",
                                 "-v", f"{downloads}:/downloads", "-e", "DEBXIANG_DOWNLOAD_CACHE=/downloads",
                                 "localhost/debxiang-builder:trixie", "python3", "/work/scripts/build.py",
                                 component, "--plan", "/transaction/plan.json", "--output", "/transaction/packages"]
                        run(*args)
                        for package in PACKAGES[component]:
                            artifact = output / f"{package}_{package_version(plan[component], component)}_amd64.deb"
                            if not artifact.is_file():
                                raise ValueError(f"Missing package: {artifact.name}")
                        # Install all outputs for this component in a clean base
                        # container and verify CLI use before committing the pool.
                        if component == "llvm-mingw":
                            run(engine, "run", "--rm", "-v", f"{output}:/packages:ro",
                                "-v", f"{ROOT}:/work:ro", "debian:trixie",
                                "sh", "/work/scripts/check-llvm-mingw.sh")
                        elif component == "ghostty":
                            # Cover both our target release and newer Debian
                            # systems where ncurses-term already owns the alias.
                            previous_pool = state / "pool" if (state / "pool").is_dir() else output
                            for suite in ("trixie", "sid"):
                                run(engine, "run", "--rm", "-v", f"{output}:/packages:ro",
                                    "-v", f"{ROOT}:/work:ro", "-v", f"{previous_pool}:/previous:ro",
                                    "debian:" + suite,
                                    "sh", "/work/scripts/check-ghostty.sh")
                        else:
                            deb_files = " ".join(
                                f"/packages/{pkg}_{package_version(plan[component], component)}_amd64.deb"
                                for pkg in PACKAGES[component]
                            )
                            command = ("apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y " + deb_files +
                                       " && " + {"uv": "uv --version && uvx --version", "zig": "zig version && printf 'pub fn main() void {}' > /tmp/smoke.zig && zig build-exe /tmp/smoke.zig -femit-bin=/tmp/smoke && /tmp/smoke", "ghostty": "ghostty +version", "chatgpt": "dpkg-query -W chatgpt && test -x /usr/bin/chatgpt", "antigravity": "dpkg-query -W antigravity && test -x /usr/bin/antigravity", "antigravity-cli": "agy --version && test -x /usr/bin/agy", "antigravity-ide": "dpkg-query -W antigravity-ide && test -x /usr/bin/antigravity-ide", "sunshine": "dpkg-query -W sunshine && test -x /usr/bin/sunshine && ldd /usr/bin/sunshine > /tmp/sunshine-ldd && ! grep -q 'not found' /tmp/sunshine-ldd", "sunshine-sid": "dpkg-query -W sunshine && test -x /usr/bin/sunshine && ldd /usr/bin/sunshine > /tmp/sunshine-ldd && ! grep -q 'not found' /tmp/sunshine-ldd", "clash-verge": "dpkg-query -W clash-verge && test -x /usr/bin/clash-verge && ldd /usr/bin/clash-verge > /tmp/clash-ldd && ! grep -q 'not found' /tmp/clash-ldd", "codex-cli": "codex --version && codex --help >/dev/null && codex completion bash >/dev/null && /usr/lib/codex-cli/codex-path/rg --version && /usr/lib/codex-cli/codex-resources/bwrap --version && ldd /usr/lib/codex-cli/codex-resources/voice/bin/codex-voice-host > /tmp/codex-voice-ldd && ! grep -q 'not found' /tmp/codex-voice-ldd"}[component])
                            if component == "sunshine-sid":
                                suites = ("sid",)
                            elif component in ("codex-cli", "clash-verge"):
                                suites = ("trixie", "sid")
                            else:
                                suites = ("trixie",)
                            if component == "codex-cli":
                                command = "apt-get update && apt-get install --no-install-recommends -y ripgrep && " + command
                            for suite in suites:
                                run(engine, "run", "--rm", "-v", f"{output}:/packages:ro", "debian:" + suite,
                                    "sh", "-ec", command)
                        completed.append(component)
                    except Exception as error:
                        failures.append(f"{component} build/install: {error}")
                        print(failures[-1], flush=True)
                        for package in PACKAGES[component]:
                            artifact = output / f"{package}_{package_version(plan[component], component)}_amd64.deb"
                            artifact.unlink(missing_ok=True)
            pool = transaction / "pool"
            if (state / "pool").exists():
                shutil.copytree(state / "pool", pool)
            else:
                pool.mkdir()
            for artifact in output.glob("*.deb"):
                shutil.copy2(artifact, pool / artifact.name)
            # 构建机仅保留近期版本，已发布历史由 NAS 和 Releases 继续提供。
            prune_packages(pool)
            # 本地模式仍保留 Pages 容量保护；NAS 模式不再上传包体到 Pages。
            if not nas_root and sum(p.stat().st_size for p in pool.glob("*.deb")) > 900 * 1024**2:
                raise RuntimeError("APT package pool exceeds the 900 MiB Pages budget")
            if not list(pool.glob("*.deb")):
                raise RuntimeError("No verified packages available: " + "; ".join(failures))
            manifest = dict(previous)
            for component in completed:
                manifest[component] = dict(plan[component], deb_version=package_version(plan[component], component))
            if site.exists():
                shutil.rmtree(site)
            fingerprint = make_repository(pool, site, state, manifest)
            # Commit verified components only after the signed index succeeds.
            (state / "pool").mkdir(exist_ok=True)
            for artifact in output.glob("*.deb"):
                shutil.copy2(artifact, state / "pool" / artifact.name)
            prune_packages(state / "pool")
            temporary_manifest = state / "manifest.json.tmp"
            temporary_manifest.write_text(json.dumps(manifest, indent=2) + "\n")
            temporary_manifest.replace(manifest_file)
            (site / "failures.json").write_text(json.dumps(failures, indent=2) + "\n")
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a") as output_file:
                    output_file.write(f"failures_count={len(failures)}\n")
                    output_file.write("changed=true\n")
                    output_file.write("manifest_sha256=" + hashlib.sha256(manifest_file.read_bytes()).hexdigest() + "\n")
            print("APT signing key:", fingerprint, flush=True)
            print("Repository prepared:", site, flush=True)
            return failures


if __name__ == "__main__":
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f"Runner interrupted by signal {signum}")
    signal.signal(signal.SIGTERM, interrupted)
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--engine", choices=["podman", "docker"], default="podman")
    args = parser.parse_args()
    failures = maintain(args.state.resolve(), args.site.resolve(), args.engine)
    if failures and not os.environ.get("GITHUB_OUTPUT"):
        raise SystemExit(1)
