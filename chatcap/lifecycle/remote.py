"""GitHub release/tag resolution, asset downloads and checksum verification.

All network access goes through the standard library so the lifecycle
commands work in a minimal environment. Network failures are raised as
``RemoteError``; callers decide whether to fall back or print a message.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_OWNER = "faridhafizh"
REPO_NAME = "chatcap"
REPO_SLUG = f"{REPO_OWNER}/{REPO_NAME}"
GITHUB_URL = "https://github.com"
API_URL = "https://api.github.com"
USER_AGENT = "chatcap-cli"

# Default Python used by the uv-based installer and fat packages. Kept here so
# the update helper and the install scripts stay in sync conceptually.
DEFAULT_PYTHON = "3.12"
GUI_REQUIREMENT = "PySide6-Essentials>=6.6"

_VERSION_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+")


class RemoteError(RuntimeError):
    """A network/remote operation failed."""


# --------------------------------------------------------------------------- #
# Versions
# --------------------------------------------------------------------------- #
def parse_version(value: str) -> tuple[int, int, int]:
    """Parse ``0.4.0`` / ``v0.4.0`` into an ``(major, minor, patch)`` tuple.

    Pre-release/build suffixes (``0.4.0-rc1``) are ignored for comparison.
    Raises ``ValueError`` for unparseable input.
    """
    match = _VERSION_RE.match(value.strip())
    if not match:
        raise ValueError(f"Not a semantic version: {value!r}")
    major, minor, patch = match.groups(default="0")
    return int(major), int(minor), int(patch)


def is_newer(latest: str, current: str) -> bool:
    """Return True when ``latest`` is strictly newer than ``current``."""
    try:
        return parse_version(latest) > parse_version(current)
    except ValueError:
        # If we cannot compare, a different tag is treated as an update.
        return latest.strip().lstrip("v") != current.strip().lstrip("v")


def version_from_tag(tag: str) -> str:
    """``v0.4.0`` -> ``0.4.0``."""
    return tag.strip().removeprefix("v")


# --------------------------------------------------------------------------- #
# URLs
# --------------------------------------------------------------------------- #
def archive_url(ref: str) -> str:
    """GitHub source archive URL for any tag or branch ref.

    The short ``/archive/<ref>.tar.gz`` form resolves both tags and branches
    and needs no local git binary.
    """
    return f"{GITHUB_URL}/{REPO_SLUG}/archive/{ref}.tar.gz"


def release_asset_url(tag: str, asset_name: str) -> str:
    return f"{GITHUB_URL}/{REPO_SLUG}/releases/download/{tag}/{asset_name}"


def setup_asset_name(version: str) -> str:
    return f"Chatcap-Setup-{version}.exe"


def deb_asset_name(version: str) -> str:
    return f"chatcap_{version}_amd64.deb"


def extension_asset_name(version: str) -> str:
    return f"chatcap-extension-{version}.zip"


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def _request(url: str, *, timeout: float = 10.0) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    return urllib.request.urlopen(
        request, timeout=timeout
    )  # noqa: S310 (fixed https host)


def _get_json(url: str, *, timeout: float = 10.0) -> Any:
    try:
        with _request(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RemoteError(str(exc)) from exc


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirect handler that captures the Location instead of following it."""

    def __init__(self) -> None:
        self.location: str | None = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        self.location = newurl
        return None


def _latest_release_tag_via_redirect(timeout: float = 8.0) -> str | None:
    """Resolve the latest release tag from the ``/releases/latest`` redirect.

    This avoids the GitHub API rate limit (60 requests/hour unauthenticated).
    """
    handler = _NoRedirect()
    opener = urllib.request.build_opener(handler)
    request = urllib.request.Request(
        f"{GITHUB_URL}/{REPO_SLUG}/releases/latest",
        headers={"User-Agent": USER_AGENT},
        method="HEAD",
    )
    try:
        opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        location = exc.headers.get("Location") if exc.headers else None
        if location:
            handler.location = location
    except (urllib.error.URLError, TimeoutError):
        return None

    location = handler.location
    if not location:
        return None
    # .../releases/tag/v0.4.0  (or .../releases when no release exists)
    marker = "/releases/tag/"
    if marker in location:
        return location.split(marker, 1)[1].split("?", 1)[0].rstrip("/")
    if location.rstrip("/").endswith("/releases"):
        return None
    return None


def _latest_release_tag_via_api() -> str | None:
    data = _get_json(f"{API_URL}/repos/{REPO_SLUG}/releases/latest")
    tag = data.get("tag_name") if isinstance(data, dict) else None
    return str(tag) if tag else None


def _latest_tag_via_tags_api() -> str | None:
    data = _get_json(f"{API_URL}/repos/{REPO_SLUG}/tags?per_page=100")
    if not isinstance(data, list):
        return None
    candidates: list[tuple[tuple[int, int, int], str]] = []
    for item in data:
        name = item.get("name", "") if isinstance(item, dict) else ""
        if not _TAG_RE.match(name):
            continue
        try:
            candidates.append((parse_version(name), name))
        except ValueError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[-1][1]


def resolve_latest_tag(*, allow_network: bool = True) -> str | None:
    """Return the newest stable release/tag (e.g. ``v0.4.0``), else ``None``.

    Order: release-page redirect → releases API → tags API. Returns ``None``
    when offline or when the repository has no releases/tags.
    """
    if not allow_network:
        return None
    for resolver in (
        _latest_release_tag_via_redirect,
        _latest_release_tag_via_api,
        _latest_tag_via_tags_api,
    ):
        try:
            tag = resolver()
        except RemoteError:
            tag = None
        if tag:
            return tag
    return None


def resolve_target_ref(
    current_version: str,
    *,
    ref: str | None = None,
    edge: bool = False,
    allow_network: bool = True,
) -> tuple[str, str, str | None]:
    """Decide which git ref an update should install.

    Returns ``(ref, channel, latest_tag)`` where channel is one of
    ``pinned`` / ``edge`` / ``stable``. When no stable release exists the
    stable channel transparently falls back to ``main``.
    """
    if ref:
        return ref, "pinned", None
    if edge:
        return "main", "edge", None

    latest_tag = resolve_latest_tag(allow_network=allow_network)
    if latest_tag:
        return latest_tag, "stable", latest_tag
    return "main", "edge", None


# --------------------------------------------------------------------------- #
# Downloads / checksums
# --------------------------------------------------------------------------- #
def download(url: str, destination: Path, *, timeout: float = 120.0) -> Path:
    """Stream a URL to ``destination`` (created parent dirs)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with (
            urllib.request.urlopen(request, timeout=timeout) as response,  # noqa: S310
            destination.open("wb") as handle,
        ):
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                handle.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RemoteError(f"Download failed for {url}: {exc}") from exc
    return destination


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_checksums(text: str) -> dict[str, str]:
    """Parse ``sha256sum`` output (``<hash>  <filename>``) into a dict."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, filename = parts
        filename = filename.strip().lstrip("*").strip()
        result[Path(filename).name] = digest.lower()
    return result


def verify_checksum(file_path: Path, expected_digest: str) -> bool:
    return sha256_file(file_path).lower() == expected_digest.strip().lower()


def fetch_release_checksums(tag: str, *, timeout: float = 30.0) -> dict[str, str]:
    """Download and parse ``SHA256SUMS.txt`` for a release."""
    url = release_asset_url(tag, "SHA256SUMS.txt")
    try:
        with _request(url, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RemoteError(str(exc)) from exc
    return parse_checksums(text)
