"""Build Debian trixie/amd64 packages inside the dedicated container."""
import argparse
from datetime import date, datetime, time, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from codex_package import install_codex_bundle
from common import download, extract, get_json, request, run, version
from ghostty_package import materialize_zig_cache
import llvm_mingw_package

GHOSTTY_KEY = "RWQlAjJC23149WL2sEpT/l0QKy7hMIFhYdQOFy0Z7z7PbneUgvlsnYcV"


def deb_version(upstream, component=None):
    # 打包修订须超过旧源版本；Ghostty 新修订包含缓存解包及正式版身份修复。
    revision = 3 if component == "ghostty" else 1
    release = (llvm_mingw_package.release_version(upstream)
               if component == llvm_mingw_package.NAME else version(upstream))
    return release + f"-100~debxiang{revision}~trixie"


def package_version(metadata, component=None):
    return metadata.get("deb_version") or deb_version(metadata["version"], component)


def control(root, name, upstream, depends="", description=""):
    directory = root / "DEBIAN"
    directory.mkdir(exist_ok=True)
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and "DEBIAN" not in p.parts)
    fields = [f"Package: {name}", f"Version: {deb_version(upstream, name)}", "Architecture: amd64",
              "Maintainer: debxiang maintainers <noreply@github.com>", "Section: devel",
              "Priority: optional", f"Installed-Size: {(size + 1023) // 1024}"]
    if depends:
        fields.append("Depends: " + depends)
    fields.append("Description: " + description)
    (directory / "control").write_text("\n".join(fields) + "\n")


def package(root, name, upstream, output):
    target = output / f"{name}_{deb_version(upstream, name)}_amd64.deb"
    command = ("dpkg-deb", "--root-owner-group", "--build", root, target)
    if name == llvm_mingw_package.NAME:
        # 固定打包时间，重试同一版本时生成相同的归档，而不是覆盖已发布资源。
        day = date.fromisoformat(upstream)
        epoch = int(datetime.combine(day, time(), timezone.utc).timestamp())
        run(*command, env=dict(os.environ, SOURCE_DATE_EPOCH=str(epoch)))
    else:
        run(*command)
    return target


def runtime_dependencies(root, binary, private_dirs=()):
    # dpkg-shlibdeps needs a minimal Debian source context.
    (root / "debian").mkdir()
    (root / "debian/control").write_text("Source: debxiang\n\nPackage: debxiang\nArchitecture: any\n")
    options = ["-l" + str(directory) for directory in private_dirs]
    if private_dirs:
        # 标识暂存包的边界，便于 dpkg 解析内部 ELF 的相对 RPATH。
        (root / "DEBIAN").mkdir(exist_ok=True)
        options.append("--ignore-missing-info")
    binaries = binary if isinstance(binary, (list, tuple)) else (binary,)
    result = run("dpkg-shlibdeps", "-O", *options, *("-e" + str(path) for path in binaries),
                 cwd=root, stdout=subprocess.PIPE, text=True)
    shutil.rmtree(root / "debian")
    return next(line.split("=", 1)[1] for line in result.stdout.splitlines() if line.startswith("shlibs:Depends="))


def _bundle_dependencies(root, bundle, extra=()):
    libraries = sorted({path.parent for path in bundle.rglob("*.so*") if path.is_file()})
    dependencies = set(extra)
    dynamic = []
    for path in bundle.rglob("*"):
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            is_elf = stream.read(4) == b"\x7fELF"
        if is_elf and "(NEEDED)" in run("readelf", "-d", path, capture_output=True, text=True).stdout:
            dynamic.append(path)
    if dynamic:
        value = runtime_dependencies(root, dynamic, libraries)
        dependencies.update(value.split(", ") if value else ())
    return ", ".join(sorted(dependencies))


def required_zig(text, zon=""):
    match = re.search(r'\.minimum_zig_version\s*=\s*"(\d+\.\d+\.\d+)"', zon)
    if match:
        return version(match[1])
    match = re.search(r'required_zig\s*=\s*(?:[^;]*?)"(\d+\.\d+\.\d+)"', text)
    if match:
        return version(match[1])
    # Upstream also expresses the version as a SemanticVersion struct.
    match = re.search(r'required_zig[^=]*=\s*[^\{]*\{([^}]+)\}', text)
    if match:
        parts = [re.search(r'\.' + key + r'\s*=\s*(\d+)', match[1]) for key in ("major", "minor", "patch")]
        if all(parts):
            return ".".join(m[1] for m in parts)
    raise ValueError("Cannot determine Ghostty's required_zig; inspect this release's build.zig")


def add_copyright(root, name, source, upstream_url):
    directory = root / "usr/share/doc" / name
    directory.mkdir(parents=True, exist_ok=True)
    candidates = [source / x for x in ("LICENSE", "LICENSE.txt", "LICENSE-MIT")]
    licenses = [p for p in candidates if p.is_file()]
    if not licenses:
        raise ValueError(f"Missing upstream license for {name}")
    (directory / "copyright").write_text("Upstream: " + upstream_url + "\n\n" +
                                        "\n\n".join(p.read_text() for p in licenses))


def build(component, metadata, output):
    if component == llvm_mingw_package.NAME:
        with tempfile.TemporaryDirectory(prefix="debxiang-llvm-mingw-") as temporary:
            root = Path(temporary) / "root"
            prefix = llvm_mingw_package.stage_toolchain(root, metadata)
            dependencies = runtime_dependencies(
                root, tuple(llvm_mingw_package.host_elf_files(prefix)), (prefix / "lib",))
            dependencies = ", ".join(filter(None, (dependencies, "python3", "perl")))
            control(root, component, metadata["version"], dependencies,
                    "LLVM-MinGW cross toolchain with UCRT and libc++")
            package(root, component, metadata["version"], output)
        return
    if component in ("chatgpt", "clash-verge", "sunshine", "sunshine-sid"):
        # Mirror the exact vendor package, including its licenses, control
        # fields and update hooks. Never relabel it as a locally built app.
        package_name = metadata.get("package_name") or component
        with tempfile.TemporaryDirectory(prefix="debxiang-vendor-") as temporary:
            original = Path(temporary) / (package_name + ".deb")
            download(metadata["url"], original, metadata["sha256"])
            expected = {"Package": package_name, "Version": metadata["deb_version"], "Architecture": "amd64"}
            for field, value in expected.items():
                actual = run("dpkg-deb", "--field", original, field, capture_output=True, text=True).stdout.strip()
                if actual != value:
                    raise ValueError(f"Official {component} {field} differs from upstream metadata")
            if original.stat().st_size != metadata["size"]:
                raise ValueError("Official vendor package size mismatch")
            shutil.copy2(original, output / f"{package_name}_{metadata['deb_version']}_amd64.deb")
        return
    upstream = version(metadata["version"])
    with tempfile.TemporaryDirectory(prefix="debxiang-") as temporary:
        work = Path(temporary)
        archive = work / ("upstream.tar.xz" if component == "zig" else "upstream.tar.gz")
        checksum = metadata.get("sha256")
        if not checksum and metadata.get("checksum_url"):
            with request(metadata["checksum_url"]) as response:
                checksum = response.read().decode().split()[0]
            if not re.fullmatch(r"[a-fA-F0-9]{64}", checksum):
                raise ValueError("Invalid upstream SHA256 file")
        download(metadata["url"], archive, checksum)
        if metadata.get("sha512"):
            with archive.open("rb") as stream:
                actual_sha512 = hashlib.file_digest(stream, "sha512").hexdigest()
            if actual_sha512 != metadata["sha512"]:
                raise ValueError(f"SHA512 mismatch: {metadata['url']}; expected {metadata['sha512']}, received {actual_sha512}")
        if component == "ghostty":
            download(metadata["url"] + ".minisig", work / "source.minisig")
            run("minisign", "-Vm", archive, "-x", work / "source.minisig", "-P", GHOSTTY_KEY)
        if component == "codex-cli":
            root = work / "root"
            bundle = install_codex_bundle(archive, root, metadata)
            dependencies = _bundle_dependencies(root, bundle, extra=("ca-certificates",))
            licenses = work / "licenses"
            licenses.mkdir()
            for name in ("LICENSE", "NOTICE"):
                download(f"https://raw.githubusercontent.com/openai/codex/{metadata['tag']}/{name}", licenses / name)
            add_copyright(root, "codex-cli", licenses, "https://github.com/openai/codex")
            shutil.copy2(licenses / "NOTICE", root / "usr/share/doc/codex-cli/NOTICE")
            run(root / "usr/bin/codex", "--version")
            control(root, "codex-cli", upstream, dependencies, "OpenAI Codex command line coding agent")
            package(root, "codex-cli", upstream, output)
            return
        if component == "antigravity-cli":
            extracted = work / "cli"
            extracted.mkdir()
            with tarfile.open(archive) as tar:
                tar.extractall(extracted, filter="data")
            binary = extracted / "antigravity"
            if not binary.is_file():
                raise ValueError("Missing antigravity binary in Antigravity CLI archive")
            root = work / "root"
            (root / "usr/bin").mkdir(parents=True)
            target = root / "usr/bin/agy"
            shutil.copy2(binary, target)
            target.chmod(0o755)
            doc_dir = root / "usr/share/doc/antigravity-cli"
            doc_dir.mkdir(parents=True)
            (doc_dir / "copyright").write_text("Upstream: https://antigravity.google\n")
            dependencies = _bundle_dependencies(root, root / "usr/bin", extra=("ca-certificates",))
            run(target, "--version")
            control(root, "antigravity-cli", upstream, dependencies, "Google Antigravity command line coding agent")
            package(root, "antigravity-cli", upstream, output)
            return
        source = extract(archive, work / "source")
        root = work / "root"
        (root / "usr/bin").mkdir(parents=True)
        if component == "uv":
            for binary in ("uv", "uvx"):
                shutil.copy2(source / binary, root / "usr/bin" / binary)
            # Official binary archive does not necessarily include licenses.
            for license_name in ("LICENSE-MIT", "LICENSE-APACHE"):
                download(f"https://raw.githubusercontent.com/astral-sh/uv/{upstream}/{license_name}", source / license_name)
            add_copyright(root, "uv", source, "https://github.com/astral-sh/uv")
            apache = root / "usr/share/doc/uv/LICENSE-APACHE"
            shutil.copy2(source / "LICENSE-APACHE", apache)
            dependency = runtime_dependencies(root, root / "usr/bin/uv")
            # Include uvx as well, even if upstream changes its dependencies.
            dependency2 = runtime_dependencies(root, root / "usr/bin/uvx")
            dependency = ", ".join(dict.fromkeys((dependency + ", " + dependency2).split(", ")))
            run(root / "usr/bin/uv", "--version")
            control(root, "uv", upstream, dependency, "Fast Python package and project manager")
            package(root, "uv", upstream, output)
        elif component == "zig":
            zig_home = root / "usr/lib/zig" / upstream
            shutil.copytree(source, zig_home)
            # Match Griffo's alternatives mechanism so zig-oldstable can
            # coexist, and upgrading removes the old provider correctly.
            scripts = root / "DEBIAN"
            scripts.mkdir()
            zig_path = f"/usr/lib/zig/{upstream}/zig"
            (scripts / "postinst").write_text(
                '#!/bin/sh\nset -e\nif [ "$1" = configure ]; then\n'
                f'    update-alternatives --install /usr/bin/zig zig {zig_path} 100\nfi\n')
            (scripts / "prerm").write_text(
                '#!/bin/sh\nset -e\ncase "$1" in remove|upgrade|deconfigure)\n'
                f'    update-alternatives --remove zig {zig_path}\n;; esac\n')
            for script in ("postinst", "prerm"):
                (scripts / script).chmod(0o755)
            add_copyright(root, "zig-stable", source, "https://ziglang.org")
            run(zig_home / "zig", "version")
            control(root, "zig-stable", upstream, "", "Zig stable compiler and standard library")
            package(root, "zig-stable", upstream, output)
            meta = work / "meta"
            meta.mkdir()
            control(meta, "zig", upstream, f"zig-stable (= {deb_version(upstream)})", "Metapackage for the stable Zig compiler")
            package(meta, "zig", upstream, output)
        elif component == "ghostty":
            zon = (source / "build.zig.zon").read_text()
            zig_version = required_zig((source / "build.zig").read_text(), zon)
            source_version = re.search(r'\.version\s*=\s*"([^"\n]+)"', zon)
            if source_version and source_version[1] != upstream:
                raise ValueError("Ghostty source version does not match the selected tag")
            zig = get_json("https://ziglang.org/download/index.json")[zig_version]["x86_64-linux"]
            download(zig["tarball"], work / "zig.tar.xz", zig["shasum"])
            compiler = extract(work / "zig.tar.xz", work / "compiler") / "zig"
            jobs = max(1, int(run("nproc", capture_output=True, text=True).stdout) * 60 // 100)
            environment = dict(os.environ, DESTDIR=str(root), ZIG_GLOBAL_CACHE_DIR=str(work / "zig-cache"),
                               PATH=str(compiler.parent) + os.pathsep + os.environ["PATH"])
            run("bash", source / "nix/build-support/fetch-zig-cache.sh", cwd=source, env=environment)
            # 0.17 将 fetch 缓存改为归档，直接进入只读 --system 会触发 Maker 断言。
            # 旧编译器已经生成解包目录，跳过这个额外的准备阶段。
            if tuple(map(int, zig_version.split("."))) >= (0, 17, 0):
                materialize_zig_cache(compiler, work / "zig-cache/p", environment)
            run(compiler, "build", "--prefix", "/usr", "--system", work / "zig-cache/p",
                "-fno-sys=harfbuzz",
                # 正式源码归档没有 Git 元数据，显式指定已验证版本以保持稳定版身份。
                "-Dversion-string=" + upstream,
                "-Doptimize=ReleaseFast", "-Dcpu=baseline",
                "-j" + str(jobs), cwd=source, env=environment)
            binary = root / "usr/bin/ghostty"
            if not binary.is_file():
                raise ValueError("Ghostty install did not produce /usr/bin/ghostty")
            # ncurses-term 拥有兼容名称 ghostty；包内只保留实际使用的 xterm-ghostty。
            # 1.4 已不生成该别名，旧版本生成时仍须移除，避免覆盖系统文件。
            (root / "usr/share/terminfo/g/ghostty").unlink(missing_ok=True)
            dependency = runtime_dependencies(root, binary)
            add_copyright(root, "ghostty", source, "https://github.com/ghostty-org/ghostty")
            version_output = run(binary, "+version", capture_output=True, text=True).stdout
            print(version_output, end="")
            # 包版本和程序自报版本必须一致，避免正式源码被标记为 dev/tip。
            if not version_output.startswith(f"Ghostty {upstream}\n"):
                raise ValueError("Ghostty binary does not report the selected stable version")
            control(root, "ghostty", upstream, dependency, "GPU accelerated terminal emulator")
            package(root, "ghostty", upstream, output)
        elif component in ("antigravity", "antigravity-ide"):
            is_ide = component == "antigravity-ide"
            install_dir = root / "usr/share" / component
            shutil.copytree(source, install_dir, symlinks=True)
            sandbox = install_dir / "chrome-sandbox"
            if sandbox.is_file():
                sandbox.chmod(0o4755)
            relative_exec = "bin/antigravity-ide" if is_ide else "antigravity"
            launcher = install_dir / relative_exec
            if not launcher.is_file():
                raise ValueError(f"Missing {relative_exec} in {component} archive")
            (root / "usr/bin" / component).symlink_to(f"/usr/share/{component}/{relative_exec}")
            apps_dir = root / "usr/share/applications"
            apps_dir.mkdir(parents=True)
            display_name = "Antigravity IDE" if is_ide else "Antigravity"
            comment = "Google Antigravity standalone IDE" if is_ide else "Google Antigravity Agent desktop app"
            (apps_dir / f"{component}.desktop").write_text(
                "[Desktop Entry]\n"
                f"Name={display_name}\n"
                f"Comment={comment}\n"
                f"Exec=/usr/bin/{component} %F\n"
                "Terminal=false\n"
                "Type=Application\n"
                "Categories=Development;IDE;\n"
                f"StartupWMClass={display_name}\n"
            )
            doc_dir = root / "usr/share/doc" / component
            doc_dir.mkdir(parents=True)
            (doc_dir / "copyright").write_text(
                "Upstream: https://antigravity.google\n"
                f"See /usr/share/{component}/LICENSES.chromium.html for bundled third-party licenses.\n"
            )
            dependencies = (
                "ca-certificates, libasound2t64 | libasound2, libatk-bridge2.0-0, libatk1.0-0, "
                "libatspi2.0-0, libc6, libcairo2, libcups2, libcurl4 | libcurl3-gnutls | libcurl3-nss, "
                "libdbus-1-3, libexpat1, libgbm1, libglib2.0-0, libgtk-3-0t64 | libgtk-3-0 | libgtk-4-1, "
                "libnspr4, libnss3, libpango-1.0-0, libstdc++6, libudev1, libx11-6, libxcb1, "
                "libxcomposite1, libxdamage1, libxext6, libxfixes3, libxkbcommon0, libxkbfile1, "
                "libxrandr2, xdg-utils"
            )
            description = "Google Antigravity standalone desktop IDE" if is_ide else "Google Antigravity Agent desktop application"
            control(root, component, upstream, dependencies, description)
            package(root, component, upstream, output)
        else:
            raise ValueError(component)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("component", choices=["uv", "zig", "ghostty", "chatgpt", "codex-cli", "clash-verge", llvm_mingw_package.NAME, "antigravity", "antigravity-cli", "antigravity-ide", "sunshine", "sunshine-sid"])
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    build(args.component, json.loads(args.plan.read_text())[args.component], args.output)
