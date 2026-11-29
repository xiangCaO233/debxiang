import hashlib
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build import deb_version
import llvm_mingw_package as package


TAG = "20261117"


def asset(variant):
    name = f"llvm-mingw-{TAG}-{variant}.tar.xz"
    return {"name": name, "digest": "sha256:" + "a" * 64, "size": 1024,
            "browser_download_url": f"{package.UPSTREAM}/releases/download/{TAG}/{name}"}


class LlvmMingwTests(unittest.TestCase):
    def test_selects_oldest_compatible_host_baseline_and_keeps_digest(self):
        expected = asset("ucrt-ubuntu-22.04-x86_64")
        release = {"tag_name": TAG, "draft": False, "prerelease": False, "assets": [
            asset("ucrt-ubuntu-24.04-x86_64"), asset("ucrt-ubuntu-22.04-aarch64"),
            asset("msvcrt-ubuntu-22.04-x86_64"), expected,
        ]}
        with patch.object(package, "get_json", return_value=release):
            result = package.discover_llvm_mingw()
        self.assertEqual(result, {"version": TAG, "asset": expected["name"],
                                  "url": expected["browser_download_url"],
                                  "sha256": "a" * 64, "size": 1024})
        self.assertEqual(deb_version(TAG, package.NAME), "20261117-100~debxiang1~trixie")

    def test_rejects_prerelease_and_missing_digest(self):
        release = {"tag_name": TAG, "draft": False, "prerelease": True, "assets": [
            dict(asset("ucrt-ubuntu-22.04-x86_64"), digest=None),
        ]}
        with patch.object(package, "get_json", return_value=release):
            with self.assertRaisesRegex(ValueError, "not stable"):
                package.discover_llvm_mingw()
            release["prerelease"] = False
            with self.assertRaisesRegex(ValueError, "no verified SHA256"):
                package.discover_llvm_mingw()

    def test_stage_preserves_links_and_keeps_system_clang_unclaimed(self):
        metadata = asset("ucrt-ubuntu-22.04-x86_64")
        metadata.update(asset=metadata["name"], url="", sha256="")
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            tree = work / metadata["asset"].removesuffix(".tar.xz")
            (tree / "bin").mkdir(parents=True)
            (tree / "LICENSE.TXT").write_text("upstream license")
            compiler = tree / "bin/clang"
            compiler.write_bytes(b"\x7fELF")
            compiler.chmod(0o755)
            for language in ("clang", "clang++"):
                (tree / "bin" / f"{package.TRIPLE}-{language}").symlink_to("clang")
            archive = work / metadata["asset"]
            with tarfile.open(archive, "w:xz") as output:
                output.add(tree, arcname=tree.name)
            metadata["size"] = archive.stat().st_size
            metadata["url"] = archive.as_uri()
            metadata["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
            root = work / "root"
            prefix = package.stage_toolchain(root, metadata)
            self.assertEqual(prefix, root / "usr/lib/llvm-mingw")
            self.assertTrue((prefix / f"bin/{package.TRIPLE}-clang++").is_symlink())
            self.assertEqual(list(package.host_elf_files(prefix)), [prefix / "bin/clang"])
            self.assertEqual({p.name for p in (root / "usr/bin").iterdir()},
                             {"llvm-mingw-clang", "llvm-mingw-clang++"})
