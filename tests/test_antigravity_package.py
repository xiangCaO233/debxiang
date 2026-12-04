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


class AntigravityPackageTests(unittest.TestCase):
    required_tools = ("dpkg", "dpkg-deb", "gpg")

    @classmethod
    def setUpClass(cls):
        missing = [tool for tool in cls.required_tools if shutil.which(tool) is None]
        if missing:
            raise unittest.SkipTest("missing Antigravity package test tools: " + ", ".join(missing))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.signer_home = self.root / "signer"
        self.signer_home.mkdir(mode=0o700)
        subprocess.run(
            [
                "gpg",
                "--homedir",
                str(self.signer_home),
                "--batch",
                "--pinentry-mode",
                "loopback",
                "--passphrase",
                "",
                "--quick-generate-key",
                "Antigravity fixture <antigravity@example.invalid>",
                "ed25519",
                "sign",
                "0",
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        listing = subprocess.run(
            ["gpg", "--homedir", str(self.signer_home), "--with-colons", "--list-keys"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        self.fingerprint = next(
            line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:")
        )
        self.key = self.root / "repo-signing-key.gpg"
        with self.key.open("wb") as output:
            subprocess.run(
                ["gpg", "--homedir", str(self.signer_home), "--export", self.fingerprint],
                check=True,
                stdout=output,
                stderr=subprocess.PIPE,
            )

        self.old_bytes = b"older antigravity package bytes\n"
        self.old_digest = hashlib.sha256(self.old_bytes).hexdigest()
        self.package_bytes = b"latest antigravity package bytes\n"
        self.package_digest = hashlib.sha256(self.package_bytes).hexdigest()
        self.packages = self.root / "Packages"
        self.packages.write_text(
            "Package: antigravity\n"
            "Version: 1.0.0-1763466940\n"
            "Architecture: amd64\n"
            "Filename: pool/antigravity-debian/antigravity_1.0.0-1763466940_amd64_old.deb\n"
            f"Size: {len(self.old_bytes)}\n"
            f"SHA256: {self.old_digest}\n"
            "Description: older signed local fixture\n\n"
            "Package: antigravity\n"
            "Version: 1.23.2-1776332190\n"
            "Architecture: amd64\n"
            "Filename: pool/antigravity-debian/antigravity_1.23.2-1776332190_amd64_new.deb\n"
            f"Size: {len(self.package_bytes)}\n"
            f"SHA256: {self.package_digest}\n"
            "Description: latest signed local fixture\n\n"
        )
        packages_digest = hashlib.sha256(self.packages.read_bytes()).hexdigest()
        self.release = self.root / "Release"
        self.release.write_text(
            "Suite: antigravity-debian\n"
            "Codename: antigravity-debian\n"
            "SHA256:\n"
            f" {packages_digest} {self.packages.stat().st_size} main/binary-amd64/Packages\n"
        )
        self.inrelease = self.root / "InRelease"
        subprocess.run(
            [
                "gpg",
                "--homedir",
                str(self.signer_home),
                "--batch",
                "--yes",
                "--local-user",
                self.fingerprint,
                "--clearsign",
                "--output",
                str(self.inrelease),
                str(self.release),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def tearDown(self):
        self.temporary.cleanup()

    def _local_download(self, url, target, expected_sha256=None):
        sources = {
            antigravity_package.KEY_URL: self.key,
            antigravity_package.BASE + "dists/antigravity-debian/InRelease": self.inrelease,
            antigravity_package.BASE + "dists/antigravity-debian/main/binary-amd64/Packages": self.packages,
        }
        source = sources[url]
        shutil.copy2(source, target)
        actual = hashlib.sha256(Path(target).read_bytes()).hexdigest()
        if expected_sha256 and actual != expected_sha256:
            Path(target).unlink()
            raise ValueError("SHA256 mismatch for local fixture")
        return actual

    def _discover(self, fingerprint=None):
        with (
            mock.patch.object(antigravity_package, "FINGERPRINT", fingerprint or self.fingerprint),
            mock.patch.object(antigravity_package, "download", side_effect=self._local_download),
        ):
            return antigravity_package.discover_antigravity()

    def test_discovery_verifies_signed_release_and_selects_latest_version(self):
        metadata = self._discover()

        self.assertEqual(metadata["version"], "1.23.2-1776332190")
        self.assertEqual(metadata["deb_version"], "1.23.2-1776332190")
        self.assertEqual(
            metadata["url"],
            antigravity_package.BASE + "pool/antigravity-debian/antigravity_1.23.2-1776332190_amd64_new.deb",
        )
        self.assertEqual(metadata["sha256"], self.package_digest)
        self.assertEqual(metadata["size"], len(self.package_bytes))
        self.assertEqual(metadata["upstream_signing_fingerprint"], self.fingerprint)

    def test_discovery_rejects_unreviewed_signing_fingerprint(self):
        with self.assertRaisesRegex(ValueError, "fingerprint changed"):
            self._discover("0" * 40)

    def test_discovery_rejects_packages_tampered_after_release_was_signed(self):
        self.packages.write_text(self.packages.read_text().replace("1.23.2-1776332190", "1.23.2-1776332191"))

        with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
            self._discover()

    def test_build_preserves_the_official_deb_byte_for_byte(self):
        package_root = self.root / "package-root"
        control = package_root / "DEBIAN/control"
        control.parent.mkdir(parents=True)
        control.write_text(
            "Package: antigravity\n"
            "Version: 1.23.2-1776332190\n"
            "Architecture: amd64\n"
            "Maintainer: Google fixture <antigravity@example.invalid>\n"
            "Description: tiny real deb fixture\n"
        )
        executable = package_root / "usr/bin/antigravity"
        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        official = self.root / "official.deb"
        subprocess.run(
            ["dpkg-deb", "--root-owner-group", "--build", str(package_root), str(official)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        digest = hashlib.sha256(official.read_bytes()).hexdigest()
        output = self.root / "output"
        output.mkdir()

        def local_package_download(url, target, expected_sha256=None):
            self.assertEqual(url, "https://example.invalid/antigravity.deb")
            shutil.copy2(official, target)
            actual = hashlib.sha256(Path(target).read_bytes()).hexdigest()
            self.assertEqual(expected_sha256, actual)
            return actual

        metadata = {
            "version": "1.23.2-1776332190",
            "deb_version": "1.23.2-1776332190",
            "url": "https://example.invalid/antigravity.deb",
            "sha256": digest,
            "size": official.stat().st_size,
        }
        with mock.patch.object(build_script, "download", side_effect=local_package_download):
            build_script.build("antigravity", metadata, output)

        mirrored = output / "antigravity_1.23.2-1776332190_amd64.deb"
        self.assertEqual(mirrored.read_bytes(), official.read_bytes())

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

        class FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch.object(antigravity_package, "request", return_value=FakeResponse(html)):
            result = antigravity_package.discover_antigravity_ide()
        self.assertEqual(result["version"], "2.9.0")
        self.assertEqual(result["build"], "4671306730438656")
        self.assertIn("Antigravity%20IDE.tar.gz", result["url"])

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
