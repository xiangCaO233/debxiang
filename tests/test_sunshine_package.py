import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "scripts"))

import build as build_script  # noqa: E402
import sunshine_package  # noqa: E402


class SunshinePackageTests(unittest.TestCase):
    required_tools = ("dpkg-deb",)

    @classmethod
    def setUpClass(cls):
        missing = [tool for tool in cls.required_tools if shutil.which(tool) is None]
        if missing:
            raise unittest.SkipTest("missing Sunshine package test tools: " + ", ".join(missing))

    def _release(self, **overrides):
        release = {
            "tag_name": "v2026.914.233613",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "sunshine_2026.914.233613-1+debiantrixie_amd64.deb",
                    "size": 13595884,
                    "digest": "sha256:" + "a" * 64,
                    "browser_download_url": "https://github.com/LizardByte/Sunshine/releases/download/v2026.914.233613/sunshine_2026.914.233613-1+debiantrixie_amd64.deb",
                },
                {
                    "name": "sunshine_2026.914.233613-1+debiantrixie_arm64.deb",
                    "size": 12795996,
                    "digest": "sha256:" + "b" * 64,
                    "browser_download_url": "https://github.com/LizardByte/Sunshine/releases/download/v2026.914.233613/sunshine_2026.914.233613-1+debiantrixie_arm64.deb",
                },
                {
                    "name": "sunshine_2026.914.233613-1+ubuntu24.04_amd64.deb",
                    "size": 11001782,
                    "digest": "sha256:" + "c" * 64,
                    "browser_download_url": "https://github.com/LizardByte/Sunshine/releases/download/v2026.914.233613/sunshine_2026.914.233613-1+ubuntu24.04_amd64.deb",
                },
                {
                    "name": "sunshine_2026.914.233613-1+ubuntu26.04_amd64.deb",
                    "size": 14345086,
                    "digest": "sha256:" + "d" * 64,
                    "browser_download_url": "https://github.com/LizardByte/Sunshine/releases/download/v2026.914.233613/sunshine_2026.914.233613-1+ubuntu26.04_amd64.deb",
                },
            ],
        }
        release.update(overrides)
        return release

    def test_selects_only_trixie_amd64_deb_and_maps_metadata(self):
        with mock.patch.object(sunshine_package, "get_json", return_value=self._release()):
            metadata = sunshine_package.discover_sunshine()

        self.assertEqual(metadata["version"], "2026.914.233613")
        self.assertEqual(metadata["deb_version"], "2026.914.233613-1+debiantrixie")
        self.assertEqual(metadata["sha256"], "a" * 64)
        self.assertEqual(metadata["size"], 13595884)
        self.assertEqual(metadata["package_name"], "sunshine")

    def test_selects_only_sid_ubuntu2604_amd64_deb(self):
        with mock.patch.object(sunshine_package, "get_json", return_value=self._release()):
            metadata = sunshine_package.discover_sunshine_sid()

        self.assertEqual(metadata["version"], "2026.914.233613")
        self.assertEqual(metadata["deb_version"], "2026.914.233613-1+ubuntu26.04")
        self.assertEqual(metadata["sha256"], "d" * 64)
        self.assertEqual(metadata["size"], 14345086)
        self.assertEqual(metadata["package_name"], "sunshine")

    def test_rejects_prerelease_and_draft(self):
        for flag in ("draft", "prerelease"):
            with mock.patch.object(sunshine_package, "get_json", return_value=self._release(**{flag: True})):
                with self.assertRaisesRegex(ValueError, "not stable"):
                    sunshine_package.discover_sunshine()

    def test_rejects_missing_trixie_amd64_asset(self):
        assets = [a for a in self._release()["assets"] if "debiantrixie_amd64" not in a["name"]]
        with mock.patch.object(sunshine_package, "get_json", return_value=self._release(assets=assets)):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                sunshine_package.discover_sunshine()

    def test_build_preserves_the_official_sunshine_deb_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package_root = root / "package-root"
            control = package_root / "DEBIAN/control"
            control.parent.mkdir(parents=True)
            control.write_text(
                "Package: sunshine\n"
                "Version: 2026.914.233613-1+debiantrixie\n"
                "Architecture: amd64\n"
                "Maintainer: LizardByte fixture <sunshine@example.invalid>\n"
                "Description: tiny real sunshine deb fixture\n"
            )
            executable = package_root / "usr/bin/sunshine"
            executable.parent.mkdir(parents=True)
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
            official = root / "official.deb"
            subprocess.run(
                ["dpkg-deb", "--root-owner-group", "--build", str(package_root), str(official)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            digest = hashlib.sha256(official.read_bytes()).hexdigest()
            output = root / "output"
            output.mkdir()

            metadata = {
                "version": "2026.914.233613",
                "deb_version": "2026.914.233613-1+debiantrixie",
                "url": "https://example.invalid/sunshine.deb",
                "sha256": digest,
                "size": official.stat().st_size,
                "package_name": "sunshine",
            }
            with mock.patch.object(build_script, "download", side_effect=lambda u, t, s=None: shutil.copy2(official, t)):
                build_script.build("sunshine", metadata, output)

            mirrored = output / "sunshine_2026.914.233613-1+debiantrixie_amd64.deb"
            self.assertEqual(mirrored.read_bytes(), official.read_bytes())

    def test_build_sunshine_sid_preserves_package_name_sunshine(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package_root = root / "package-root"
            control = package_root / "DEBIAN/control"
            control.parent.mkdir(parents=True)
            control.write_text(
                "Package: sunshine\n"
                "Version: 2026.914.233613-1+ubuntu26.04\n"
                "Architecture: amd64\n"
                "Maintainer: LizardByte fixture <sunshine@example.invalid>\n"
                "Description: tiny real sunshine sid deb fixture\n"
            )
            executable = package_root / "usr/bin/sunshine"
            executable.parent.mkdir(parents=True)
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
            official = root / "official.deb"
            subprocess.run(
                ["dpkg-deb", "--root-owner-group", "--build", str(package_root), str(official)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            digest = hashlib.sha256(official.read_bytes()).hexdigest()
            output = root / "output"
            output.mkdir()

            metadata = {
                "version": "2026.914.233613",
                "deb_version": "2026.914.233613-1+ubuntu26.04",
                "url": "https://example.invalid/sunshine-sid.deb",
                "sha256": digest,
                "size": official.stat().st_size,
                "package_name": "sunshine",
            }
            with mock.patch.object(build_script, "download", side_effect=lambda u, t, s=None: shutil.copy2(official, t)):
                build_script.build("sunshine-sid", metadata, output)

            mirrored = output / "sunshine_2026.914.233613-1+ubuntu26.04_amd64.deb"
            self.assertEqual(mirrored.read_bytes(), official.read_bytes())


if __name__ == "__main__":
    unittest.main()
