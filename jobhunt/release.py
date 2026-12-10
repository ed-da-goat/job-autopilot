"""Find the newest published release wheel of Job Autopilot on GitHub."""

from __future__ import annotations

import requests

LATEST_URL = "https://api.github.com/repos/ed-da-goat/job-autopilot/releases/latest"
WINDOWS_UPDATE_LINE = (
    'powershell -ExecutionPolicy ByPass -c "irm '
    'https://raw.githubusercontent.com/ed-da-goat/job-autopilot/main/install.ps1 | iex"'
)


def wheel_url_from_release(release: dict) -> str:
    """The download URL of the .whl asset in a GitHub release payload."""
    for asset in release.get("assets", []):
        if str(asset.get("name", "")).endswith(".whl"):
            return str(asset["browser_download_url"])
    raise RuntimeError("The latest release has no installable file attached.")


def latest_wheel_url(url: str = LATEST_URL) -> str:
    # requests (a runtime dependency) carries its own certificate bundle (certifi). urllib
    # relies on the Python build's OpenSSL store, which python.org's macOS Python leaves empty
    # until its "Install Certificates" step runs, so `jobhunt update` failed there (v0.1.0/1).
    # httpx is a dev-only dependency: importing it broke the installed v0.1.2.
    try:
        response = requests.get(
            url,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "jobhunt"},
            timeout=30,
        )
        response.raise_for_status()
        release = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RuntimeError(f"Could not reach GitHub to look for a new version ({exc}).") from exc
    return wheel_url_from_release(release)
