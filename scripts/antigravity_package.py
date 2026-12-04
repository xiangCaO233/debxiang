"""Discover official Antigravity App, CLI, and standalone IDE releases."""
import gzip
import re
from common import get_json, request, version

CLI_MANIFEST_URL = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_amd64.json"
DOWNLOAD_PAGE_URL = "https://antigravity.google/download"
APP_URL_RE = re.compile(
    r"https://storage\.googleapis\.com/antigravity-public/antigravity-hub/"
    r"(\d+\.\d+\.\d+)-(\d+)/linux-x64/Antigravity\.tar\.gz"
)
IDE_URL_RE = re.compile(
    r"https://edgedl\.me\.gvt1\.com/edgedl/release2/j0qc3/antigravity/stable/"
    r"(\d+\.\d+\.\d+)-(\d+)/linux-x64/Antigravity(?:%20| )IDE\.tar\.gz"
)


def _fetch_download_page():
    with request(DOWNLOAD_PAGE_URL) as response:
        final_url = response.geturl() if hasattr(response, "geturl") else DOWNLOAD_PAGE_URL
        encoding = (response.headers.get("Content-Encoding") or "").lower() if hasattr(response, "headers") else ""
        raw = response.read()
    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    html = raw.decode("utf-8", errors="replace")
    return final_url, encoding, raw, html


def _discover_from_download_page(pattern, label):
    final_url, encoding, raw, html = _fetch_download_page()
    match = pattern.search(html)
    if not match:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        title = title_match[1].strip() if title_match else "unknown"
        raise ValueError(
            f"Cannot find Linux x64 {label} download URL on official download page "
            f"(url={final_url}, encoding={encoding!r}, bytes={len(raw)}, title={title!r}, head={raw[:24]!r})"
        )
    return {"version": version(match[1]), "build": match[2], "url": match[0].replace(" ", "%20")}


def discover_antigravity():
    return _discover_from_download_page(APP_URL_RE, "Antigravity App")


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
    return _discover_from_download_page(IDE_URL_RE, "Antigravity IDE")
