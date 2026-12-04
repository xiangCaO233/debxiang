"""Create a signed APT repository from complete Debian packages."""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
from functools import cmp_to_key
from common import run

SUITES = ("trixie", "sid")


def _package_suite(name, package_version):
    """Return 'trixie', 'sid', or None (shared across all suites)."""
    if name == "sunshine":
        if "+ubuntu" in package_version:
            return "sid"
        if "+debiantrixie" in package_version:
            return "trixie"
    return None


def prune_packages(pool, keep=3):
    """限制构建机的工作集；已发布的 NAS 下载文件由发布器长期保留。"""
    groups = {}
    for path in pool.glob("*.deb"):
        name = run("dpkg-deb", "--field", path, "Package", capture_output=True, text=True).stdout.strip()
        package_version = run("dpkg-deb", "--field", path, "Version", capture_output=True, text=True).stdout.strip()
        suite = _package_suite(name, package_version) or "shared"
        groups.setdefault((name, suite), []).append((package_version, path))

    def compare(a, b):
        import subprocess
        if a[0] == b[0]:
            return 0
        result = subprocess.run(["dpkg", "--compare-versions", a[0], "gt", b[0]], check=False)
        if result.returncode not in (0, 1):
            raise ValueError("Invalid Debian package version")
        return -1 if result.returncode == 0 else 1

    for (name, _), group in groups.items():
        retained = 1 if name in ("antigravity", "antigravity-cli", "antigravity-ide", "chatgpt", "clash-verge", "codex-cli") else keep
        for _, path in sorted(group, key=cmp_to_key(compare))[retained:]:
            path.unlink()


def signing_key(state):
    home = state / "gnupg"
    home.mkdir(mode=0o700, exist_ok=True)
    home.chmod(0o700)
    key_file = state / "signing-key.txt"
    if not key_file.exists():
        existing = run("gpg", "--homedir", home, "--with-colons", "--list-secret-keys",
                       capture_output=True, text=True).stdout
        if "sec:" not in existing:
            run("gpg", "--homedir", home, "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                "--quick-generate-key", "debxiang APT signing key <noreply@github.com>", "ed25519", "sign", "0")
        keys = run("gpg", "--homedir", home, "--with-colons", "--list-secret-keys",
                   capture_output=True, text=True).stdout
        fingerprint = next(line.split(":")[9] for line in keys.splitlines() if line.startswith("fpr:"))
        key_file.write_text(fingerprint + "\n")
    return home, key_file.read_text().strip()


def _write_suite_index(site, suite, home, key):
    packages_dir = site / "dists" / suite / "main/binary-amd64"
    packages_dir.mkdir(parents=True, exist_ok=True)
    scan_roots = ["pool/main"]
    suite_pool = site / "pool" / suite
    if suite_pool.is_dir() and any(suite_pool.glob("*.deb")):
        scan_roots.append(f"pool/{suite}")
    with (packages_dir / "Packages").open("wb") as output:
        for scan_root in scan_roots:
            run("apt-ftparchive", "packages", scan_root, cwd=site, stdout=output)
    with (packages_dir / "Packages").open("rb") as source:
        with (packages_dir / "Packages.gz").open("wb") as destination_stream:
            with gzip.GzipFile(fileobj=destination_stream, mode="wb", mtime=0) as compressed:
                shutil.copyfileobj(source, compressed)
    # NAS 发布时先写内容寻址索引，旧 Release 与新 Packages 交错也能正确下载。
    # 不删除已发布的 by-hash 文件，让仍持有旧签名索引的客户端完成更新。
    for index in (packages_dir / "Packages", packages_dir / "Packages.gz"):
        for algorithm, directory in (("sha256", "SHA256"), ("sha512", "SHA512")):
            digest = hashlib.new(algorithm, index.read_bytes()).hexdigest()
            target = packages_dir / "by-hash" / directory / digest
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(index, target)
    release_dir = site / "dists" / suite
    with (release_dir / "Release").open("wb") as output:
        run("apt-ftparchive", "-o", "APT::FTPArchive::Release::Origin=debxiang",
            "-o", "APT::FTPArchive::Release::Label=debxiang",
            "-o", f"APT::FTPArchive::Release::Suite={suite}",
            "-o", f"APT::FTPArchive::Release::Codename={suite}",
            "-o", "APT::FTPArchive::Release::Architectures=amd64",
            "-o", "APT::FTPArchive::Release::Components=main",
            "-o", "APT::FTPArchive::Release::Acquire-By-Hash=yes",
            "release", f"dists/{suite}", cwd=site, stdout=output)
    args = ["gpg", "--homedir", home, "--batch", "--yes", "--local-user", key]
    run(*args, "--clearsign", "--output", release_dir / "InRelease", release_dir / "Release")
    run(*args, "--armor", "--detach-sign", "--output", release_dir / "Release.gpg", release_dir / "Release")


def make_repository(pool, site, state, manifest):
    site.mkdir(parents=True, exist_ok=True)
    shared_destination = site / "pool/main"
    shared_destination.mkdir(parents=True, exist_ok=True)
    for path in sorted(pool.glob("*.deb")):
        name = run("dpkg-deb", "--field", path, "Package", capture_output=True, text=True).stdout.strip()
        package_version = run("dpkg-deb", "--field", path, "Version", capture_output=True, text=True).stdout.strip()
        suite = _package_suite(name, package_version)
        target_dir = site / "pool" / suite if suite else shared_destination
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target_dir / path.name)
    home, key = signing_key(state)
    for suite in SUITES:
        _write_suite_index(site, suite, home, key)
    with (site / "debxiang.asc").open("wb") as output:
        run("gpg", "--homedir", home, "--armor", "--export", key, stdout=output)
    (site / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (site / ".nojekyll").touch()
    sums = []
    for package in sorted((site / "pool").rglob("*.deb")):
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        sums.append(f"{digest}  {package.relative_to(site)}")
    (site / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    (site / "index.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>debxiang APT repository</title>'
        '<h1>debxiang</h1><p>Debian trixie &amp; sid / amd64: uv, zig, zig-stable, ghostty, chatgpt, codex-cli, clash-verge, llvm-mingw, antigravity, antigravity-cli, antigravity-ide, sunshine.</p>'
        '<p><a href="debxiang.asc">APT signing key</a> · '
        '<a href="manifest.json">Build manifest</a> · <a href="SHA256SUMS">Checksums</a></p>'
        '<p>Signing key fingerprint: <code>' + key + '</code></p>')
    return key
