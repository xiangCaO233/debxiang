"""Discover the original Antigravity .deb through Google's signed APT index."""
from functools import cmp_to_key
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.parse import urljoin
from common import download, run
from openai_package import paragraphs, primary_fingerprints

BASE = "https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev/"
# Reviewed fingerprint for Google Artifact Registry Repository Signer.
# A primary-key rotation requires review here.
FINGERPRINT = "35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3"
KEY_URL = "https://us-central1-apt.pkg.dev/doc/repo-signing-key.gpg"


def _compare_versions(left, right):
    a, b = left["Version"], right["Version"]
    if a == b:
        return 0
    result = subprocess.run(["dpkg", "--compare-versions", a, "gt", b], check=False)
    if result.returncode not in (0, 1):
        raise ValueError(f"Invalid Antigravity package version: {a!r} vs {b!r}")
    return -1 if result.returncode == 0 else 1


def discover_antigravity():
    with tempfile.TemporaryDirectory(prefix="debxiang-antigravity-") as temporary:
        root = Path(temporary)
        key = root / "key.gpg"
        download(KEY_URL, key)
        listing = run("gpg", "--homedir", root, "--batch", "--show-keys", "--with-colons", key,
                      capture_output=True, text=True).stdout
        if primary_fingerprints(listing) != [FINGERPRINT]:
            raise ValueError("Antigravity signing-key fingerprint changed; review the official signing key")
        run("gpg", "--homedir", root, "--batch", "--import", key, capture_output=True)
        inrelease = root / "InRelease"
        download(BASE + "dists/antigravity-debian/InRelease", inrelease)
        release = root / "Release"
        run("gpg", "--homedir", root, "--batch", "--no-auto-key-retrieve", "--no-auto-key-import",
            "--output", release, "--decrypt", inrelease, capture_output=True)
        hashes = paragraphs(release.read_text())[0]["SHA256"]
        index_path = "main/binary-amd64/Packages"
        digest, size, _ = next(line.split() for line in hashes.splitlines()
                               if line.strip() and line.split()[-1] == index_path)
        index = root / "Packages"
        download(BASE + "dists/antigravity-debian/" + index_path, index, digest)
        if index.stat().st_size != int(size):
            raise ValueError("Antigravity Packages size differs from the signed release")
        packages = [p for p in paragraphs(index.read_text())
                    if p.get("Package") == "antigravity" and p.get("Architecture") == "amd64"]
        if not packages:
            raise ValueError("No Antigravity amd64 package found in the official APT index")
        for pkg in packages:
            run("dpkg", "--validate-version", pkg["Version"], capture_output=True)
        package = sorted(packages, key=cmp_to_key(_compare_versions))[0]
        filename = PurePosixPath(package["Filename"])
        if filename.is_absolute() or ".." in filename.parts or ":" in package["Filename"]:
            raise ValueError("Unexpected Antigravity package filename")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", package["SHA256"]):
            raise ValueError("Missing official package SHA256")
        return {"version": package["Version"], "deb_version": package["Version"],
                "url": urljoin(BASE, str(filename)), "sha256": package["SHA256"],
                "size": int(package["Size"]), "source_repository": BASE,
                "upstream_signing_fingerprint": FINGERPRINT}
