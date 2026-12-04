"""Discover the original LizardByte Sunshine Debian trixie amd64 package."""
import re

from common import get_json, version


RELEASE_API = "https://api.github.com/repos/LizardByte/Sunshine/releases/latest"


def discover_sunshine():
    release = get_json(RELEASE_API, api=True)
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("Sunshine latest release is not stable")

    upstream_version = version(release.get("tag_name", ""))
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Sunshine release has no asset list")

    asset_pattern = re.compile(
        rf"^sunshine_(?P<deb_version>{re.escape(upstream_version)}-[0-9]+\+debiantrixie)_amd64\.deb$"
    )
    candidates = []
    for asset in assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            continue
        match = asset_pattern.fullmatch(asset["name"])
        if match:
            candidates.append((asset, match["deb_version"]))
    if len(candidates) != 1:
        raise ValueError("Expected exactly one Sunshine Debian trixie amd64 DEB asset")

    asset, deb_version = candidates[0]
    digest = asset.get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest):
        raise ValueError("Sunshine amd64 DEB has no valid SHA256 digest")
    size = asset.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValueError("Sunshine amd64 DEB has no valid size")
    url = asset.get("browser_download_url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("Sunshine amd64 DEB has no valid download URL")

    return {"version": upstream_version, "deb_version": deb_version,
            "url": url, "sha256": digest.removeprefix("sha256:").lower(),
            "size": size, "package_name": "sunshine"}
