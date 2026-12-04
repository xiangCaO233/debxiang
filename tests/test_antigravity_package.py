import gzip
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "scripts"))

import antigravity_package  # noqa: E402
import build as build_script  # noqa: E402


class FakeResponse(io.BytesIO):
    def __init__(self, data, headers=None, url=antigravity_package.DOWNLOAD_PAGE_URL):
        super().__init__(data)
        self.headers = headers or {}
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class AntigravityPackageTests(unittest.TestCase):
    required_tools = ("dpkg-deb",)

    @classmethod
    def setUpClass(cls):
        missing = [tool for tool in cls.required_tools if shutil.which(tool) is None]
        if missing:
            raise unittest.SkipTest("missing Antigravity package test tools: " + ", ".join(missing))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_discover_antigravity_app_parses_gzip_download_page(self):
        html = (
            '<a href="https://storage.googleapis.com/antigravity-public/antigravity-hub/'
            '2.38.0-6251994718011392/linux-x64/Antigravity.tar.gz">Download</a>'
        ).encode()
        compressed = gzip.compress(html)
        response = FakeResponse(compressed, headers={"Content-Encoding": "gzip"})

        with mock.patch.object(antigravity_package, "request", return_value=response):
            result = antigravity_package.discover_antigravity()

        self.assertEqual(result["version"], "2.38.0")
        self.assertEqual(result["build"], "6251994718011392")
        self.assertIn("antigravity-hub/2.38.0-6251994718011392/linux-x64/Antigravity.tar.gz", result["url"])

    def test_discover_antigravity_cli_validates_manifest(self):
        sha512 = "a" * 128
        payload = {
            "version": "1.5.23",
            "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.23-1/linux-x64/cli_linux_x64.tar.gz",
            "sha512": sha512,
        }
        with mock.patch.object(antigravity_package, "get_json", return_value=payload):
            result = antigravity_package.discover_antigravity_cli()
        self.assertEqual(result, payload)

        with mock.patch.object(antigravity_package, "get_json", return_value={**payload, "sha512": "bad"}):
            with self.assertRaisesRegex(ValueError, "SHA512"):
                antigravity_package.discover_antigravity_cli()

    def test_discover_antigravity_ide_parses_download_page(self):
        html = (
            '<a href="https://edgedl.me.gvt1.com/edgedl/release2/j0qc3/antigravity/stable/'
            '2.9.0-4671306730438656/linux-x64/Antigravity%20IDE.tar.gz">Download</a>'
        ).encode()

        with mock.patch.object(antigravity_package, "request", return_value=FakeResponse(html)):
            result = antigravity_package.discover_antigravity_ide()
        self.assertEqual(result["version"], "2.9.0")
        self.assertEqual(result["build"], "4671306730438656")
        self.assertIn("Antigravity%20IDE.tar.gz", result["url"])

    def test_build_antigravity_app_packages_bundle_and_desktop_entry(self):
        tarball = self.root / "app.tar.gz"
        launcher = b"#!/bin/sh\nexit 0\n"
        license_html = b"<html>Chromium Licenses</html>\n"
        with tarfile.open(tarball, "w:gz") as tar:
            root_dir = tarfile.TarInfo("Antigravity-x64")
            root_dir.type = tarfile.DIRTYPE
            root_dir.mode = 0o755
            tar.addfile(root_dir)

            entry = tarfile.TarInfo("Antigravity-x64/antigravity")
            entry.size = len(launcher)
            entry.mode = 0o755
            tar.addfile(entry, io.BytesIO(launcher))

            lic = tarfile.TarInfo("Antigravity-x64/LICENSES.chromium.html")
            lic.size = len(license_html)
            lic.mode = 0o644
            tar.addfile(lic, io.BytesIO(license_html))

        output = self.root / "out-app"
        output.mkdir()
        with mock.patch.object(build_script, "download", side_effect=lambda u, t, s=None: shutil.copy2(tarball, t)):
            build_script.build(
                "antigravity",
                {"version": "2.38.0", "build": "6251994718011392", "url": "https://example.invalid/Antigravity.tar.gz"},
                output,
            )

        deb = output / "antigravity_2.38.0-100~debxiang1~trixie_amd64.deb"
        self.assertTrue(deb.is_file())
        contents = subprocess.run(["dpkg-deb", "-c", str(deb)], check=True, capture_output=True, text=True).stdout
        self.assertIn("./usr/bin/antigravity", contents)
        self.assertIn("./usr/share/antigravity/antigravity", contents)
        self.assertIn("./usr/share/applications/antigravity.desktop", contents)

    def test_build_antigravity_cli_packages_agy_and_verifies_sha512(self):
        tarball = self.root / "cli.tar.gz"
        script = b"#!/bin/sh\necho agy 1.5.23\n"
        with tarfile.open(tarball, "w:gz") as tar:
            info = tarfile.TarInfo("antigravity")
            info.size = len(script)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(script))
        digest = hashlib.sha512(tarball.read_bytes()).hexdigest()
        output = self.root / "out-cli"
        output.mkdir()

        with mock.patch.object(build_script, "download", side_effect=lambda u, t, s=None: shutil.copy2(tarball, t)):
            build_script.build(
                "antigravity-cli",
                {"version": "1.5.23", "url": "https://example.invalid/cli.tar.gz", "sha512": digest},
                output,
            )

        deb = output / "antigravity-cli_1.5.23-100~debxiang1~trixie_amd64.deb"
        self.assertTrue(deb.is_file())
        contents = subprocess.run(["dpkg-deb", "-c", str(deb)], check=True, capture_output=True, text=True).stdout
        self.assertIn("./usr/bin/agy", contents)

    def test_build_antigravity_ide_packages_bundle_and_desktop_entry(self):
        tarball = self.root / "ide.tar.gz"
        launcher = b"#!/bin/sh\nexit 0\n"
        license_html = b"<html>Chromium Licenses</html>\n"
        with tarfile.open(tarball, "w:gz") as tar:
            root_dir = tarfile.TarInfo("Antigravity IDE")
            root_dir.type = tarfile.DIRTYPE
            root_dir.mode = 0o755
            tar.addfile(root_dir)

            bin_dir = tarfile.TarInfo("Antigravity IDE/bin")
            bin_dir.type = tarfile.DIRTYPE
            bin_dir.mode = 0o755
            tar.addfile(bin_dir)

            entry = tarfile.TarInfo("Antigravity IDE/bin/antigravity-ide")
            entry.size = len(launcher)
            entry.mode = 0o755
            tar.addfile(entry, io.BytesIO(launcher))

            lic = tarfile.TarInfo("Antigravity IDE/LICENSES.chromium.html")
            lic.size = len(license_html)
            lic.mode = 0o644
            tar.addfile(lic, io.BytesIO(license_html))

        output = self.root / "out-ide"
        output.mkdir()
        with mock.patch.object(build_script, "download", side_effect=lambda u, t, s=None: shutil.copy2(tarball, t)):
            build_script.build(
                "antigravity-ide",
                {"version": "2.9.0", "build": "4671306730438656", "url": "https://example.invalid/ide.tar.gz"},
                output,
            )

        deb = output / "antigravity-ide_2.9.0-100~debxiang1~trixie_amd64.deb"
        self.assertTrue(deb.is_file())
        contents = subprocess.run(["dpkg-deb", "-c", str(deb)], check=True, capture_output=True, text=True).stdout
        self.assertIn("./usr/bin/antigravity-ide", contents)
        self.assertIn("./usr/share/antigravity-ide/bin/antigravity-ide", contents)
        self.assertIn("./usr/share/applications/antigravity-ide.desktop", contents)


if __name__ == "__main__":
    unittest.main()
