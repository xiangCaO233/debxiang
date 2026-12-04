"""Discover official Antigravity .deb, CLI, and standalone IDE releases."""
from functools import cmp_to_key
import gzip
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.parse import urljoin
from common import download, get_json, request, run, version
from openai_package import paragraphs, primary_fingerprints

BASE = "https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev/"
# Reviewed fingerprint for Google Artifact Registry Repository Signer.
# A primary-key rotation requires review here.
FINGERPRINT = "35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3"
KEY_URL = "https://us-central1-apt.pkg.dev/doc/repo-signing-key.gpg"

CLI_MANIFEST_URL = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_amd64.json"
DOWNLOAD_PAGE_URL = "https://antigravity.google/download"
IDE_URL_RE = re.compile(
    r"https://edgedl\.me\.gvt1\.com/edgedl/release2/j0qc3/antigravity/stable/"
    r"(\d+\.\d+\.\d+)-(\d+)/linux-x64/Antigravity(?:%20| )IDE\.tar\.gz"
)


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


def discover_antigravity_cli():
    data = get_json(CLI_MANIFEST_URL)
    cli_version = version(data["version"])
    url = data["url"]
    if not url.startswith("https://"):
        raise ValueError(f"Unexpected Antigravity CLI URL: {url!r}")
    sha512 = (data.get("sha512") or "").lower()
    if not re.fullmatch(r"[a-f0-9]{128}", sha512):
        raise ValueError("Antigravity CLI manifest has no valid SHA512 digest")
    return {"version": cli_version, "url": url, "sha512": sha512}


def discover_antigravity_ide():
    with request(DOWNLOAD_PAGE_URL) as response:
        final_url = response.geturl() if hasattr(response, "geturl") else DOWNLOAD_PAGE_URL
        encoding = (response.headers.get("Content-Encoding") or "").lower() if hasattr(response, "headers") else ""
        raw = response.read()
    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    html = raw.decode("utf-8", errors="replace")
    match = IDE_URL_RE.search(html)
    if not match:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        title = title_match[1].strip() if title_match else "unknown"
        raise ValueError(
            f"Cannot find Linux x64 Antigravity IDE download URL on official download page "
            f"(url={final_url}, encoding={encoding!r}, bytes={len(raw)}, title={title!r}, head={raw[:24]!r})"
        )
    return {"version": version(match[1]), "build": match[2], "url": match[0].replace(" ", "%20")}
