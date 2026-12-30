"""Locate or fetch the browser extension for ``chatcap extension``.

Resolution order:

1. ``extension/`` in a source checkout (development / editable install).
2. ``extension/`` shipped next to a native package receipt (fat Setup/deb).
3. A managed copy in the user data directory, downloaded from the matching
   GitHub release asset or source archive.

Browsers do not allow silent extension installation, so this only prepares
the unpacked folder and prints the manual load steps.
"""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

from .. import __version__
from . import remote
from .paths import extension_data_dir, find_native_receipt, package_root

EXTENSION_MANIFEST = "manifest.json"


def find_dev_extension() -> Path | None:
    """Return the extension folder when running from a source checkout."""
    candidate = package_root() / "extension"
    if (candidate / EXTENSION_MANIFEST).is_file():
        return candidate
    return None


def find_native_extension() -> Path | None:
    """Return the extension folder shipped inside a fat native package."""
    receipt = find_native_receipt()
    if receipt is None:
        return None
    candidate = receipt.parent / "extension"
    if (candidate / EXTENSION_MANIFEST).is_file():
        return candidate
    return None


def managed_extension_dir() -> Path:
    return extension_data_dir()


def ensure_extension(*, update: bool = False) -> tuple[Path, str]:
    """Make sure an unpacked extension exists and return ``(path, source)``.

    ``source`` is one of ``dev``, ``native``, ``managed``.
    """
    dev = find_dev_extension()
    if dev is not None:
        # A source tree is the user's own checkout; never overwrite it.
        return dev, "dev"

    native = find_native_extension()
    if native is not None and not update:
        return native, "native"

    target = managed_extension_dir()
    if (target / EXTENSION_MANIFEST).is_file() and not update:
        return target, "managed"

    _download_extension(target)
    if not (target / EXTENSION_MANIFEST).is_file():
        raise RuntimeError("Extension download finished but manifest.json is missing.")
    return target, "managed"


def _download_extension(target: Path) -> None:
    """Fetch the extension from a release zip, falling back to source archive."""
    version = __version__
    tag = f"v{version}"

    # 1) Dedicated release asset (zip with manifest.json at its root).
    try:
        asset_url = remote.release_asset_url(tag, remote.extension_asset_name(version))
        data = _fetch_bytes(asset_url)
        _extract_zip(data, target, strip_extension_prefix=False)
        if (target / EXTENSION_MANIFEST).is_file():
            return
    except remote.RemoteError:
        pass

    # 2) Source archive for the matching tag, then main.
    for ref in (tag, "main"):
        try:
            data = _fetch_bytes(remote.archive_url(ref))
            _extract_tar_extension(data, target)
            if (target / EXTENSION_MANIFEST).is_file():
                return
        except remote.RemoteError:
            continue

    raise RuntimeError(
        "Could not download the extension. Check your network or clone the "
        "repository and load the extension/ folder manually."
    )


def _fetch_bytes(url: str, *, timeout: float = 120.0) -> bytes:
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": remote.USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.read()
    except Exception as exc:  # urllib errors + HTTP errors all become RemoteError
        raise remote.RemoteError(str(exc)) from exc


# --------------------------------------------------------------------------- #
# Safe extraction (Python 3.10 compatible; no tarfile data filter)
# --------------------------------------------------------------------------- #
def _is_within(base: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(base.resolve())
    except (ValueError, OSError):
        return False
    return True


def _extract_zip(
    data: bytes, destination: Path, *, strip_extension_prefix: bool
) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            relative = _strip_to_extension(name) if strip_extension_prefix else name
            if relative is None:
                continue
            out_path = destination / relative
            if not _is_within(destination, out_path):
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, out_path.open("wb") as dst:
                dst.write(src.read())


def _extract_tar_extension(data: bytes, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            relative = _strip_to_extension(member.name.replace("\\", "/"))
            if relative is None:
                continue
            out_path = destination / relative
            if not _is_within(destination, out_path):
                continue
            source = archive.extractfile(member)
            if source is None:
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with source, out_path.open("wb") as dst:
                dst.write(source.read())


def _strip_to_extension(name: str) -> str | None:
    """Return the path relative to the archive's ``extension/`` directory.

    Handles both source archives (``chatcap-0.4.0/extension/manifest.json``)
    and extension-only archives (``manifest.json`` at root).
    """
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts:
        return None
    if parts[0] == "extension":
        return "/".join(parts[1:]) or None
    for index, part in enumerate(parts):
        if part == "extension":
            remainder = parts[index + 1 :]
            return "/".join(remainder) if remainder else None
    # Extension-only zip: manifest.json and friends at the archive root.
    if EXTENSION_MANIFEST in parts or parts[0] in {
        "src",
        "sidepanel",
        "background",
        "icons",
    }:
        return "/".join(parts)
    return None
