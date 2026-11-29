"""Select and preserve upstream Linux-hosted LLVM-MinGW UCRT toolchains."""
from datetime import date
from pathlib import Path
import re
import shutil
import tempfile

from common import download, extract, get_json


NAME = "llvm-mingw"
PREFIX = Path("usr/lib/llvm-mingw")
UPSTREAM = "https://github.com/mstorsjo/llvm-mingw"
TRIPLE = "x86_64-w64-mingw32"


def release_version(tag):
    if not re.fullmatch(r"[0-9]{8}", tag):
        raise ValueError(f"Not a dated llvm-mingw stable release: {tag}")
    date.fromisoformat(tag)
    return tag


def discover_llvm_mingw():
    release = get_json("https://api.github.com/repos/mstorsjo/llvm-mingw/releases/latest", api=True)
    if release["draft"] or release["prerelease"]:
        raise ValueError("llvm-mingw release is not stable")
    tag = release_version(release["tag_name"])
    pattern = re.compile(rf"llvm-mingw-{tag}-ucrt-ubuntu-([0-9]+)\.([0-9]+)-x86_64\.tar\.xz")
    candidates = []
    for asset in release["assets"]:
        if match := pattern.fullmatch(asset["name"]):
            candidates.append((tuple(map(int, match.groups())), asset))
    if not candidates:
        raise ValueError(f"llvm-mingw {tag} has no Linux x86_64 UCRT archive")
    # 上游可能并行发布多个 Ubuntu 基线，优先取对宿主 glibc 要求更低的版本。
    _, asset = min(candidates, key=lambda item: item[0])
    digest = asset.get("digest") or ""
    size = asset["size"]
    url = f"{UPSTREAM}/releases/download/{tag}/{asset['name']}"
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest) or size <= 0:
        raise ValueError("llvm-mingw archive has no verified SHA256 or size")
    if url != asset["browser_download_url"]:
        raise ValueError("llvm-mingw archive URL does not match the upstream release")
    return {"version": tag, "asset": asset["name"], "url": url,
            "sha256": digest.removeprefix("sha256:"), "size": size}


def stage_toolchain(root, metadata):
    # 保留上游目录、文件与内部链接。Clang 的资源目录、sysroot 及宿主私有库按相对路径查找。
    with tempfile.TemporaryDirectory(prefix="llvm-mingw-", dir=root.parent) as temporary:
        work = Path(temporary)
        archive = work / "llvm-mingw.tar.xz"
        download(metadata["url"], archive, metadata["sha256"])
        if archive.stat().st_size != metadata["size"]:
            raise ValueError("llvm-mingw archive size differs from upstream metadata")
        tree = extract(archive, work / "unpacked")
        if tree.name != metadata["asset"].removesuffix(".tar.xz"):
            raise ValueError("Unexpected llvm-mingw archive root")

        prefix = root / PREFIX
        prefix.parent.mkdir(parents=True)
        tree.rename(prefix)

    commands = root / "usr/bin"
    commands.mkdir()
    for language in ("clang", "clang++"):
        target = PREFIX / "bin" / f"{TRIPLE}-{language}"
        if not (root / target).is_file():
            raise ValueError(f"llvm-mingw archive lacks {target.name}")
        # 以原包装器文件名启动，保留其用于决定目标架构与 C++ 驱动模式的 argv[0]。
        entry = commands / f"llvm-mingw-{language}"
        entry.write_text(f'#!/bin/sh\nexec /{target} "$@"\n')
        entry.chmod(0o755)
    documentation = root / "usr/share/doc" / NAME
    documentation.mkdir(parents=True)
    shutil.copyfile(prefix / "LICENSE.TXT", documentation / "copyright")
    return prefix


def host_elf_files(prefix):
    # 分析本机 ELF 的运行依赖。Windows DLL、目标归档和同一 ELF 的别名不参加。
    for folder in (prefix / "bin", prefix / "lib"):
        for path in sorted(folder.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    yield path
