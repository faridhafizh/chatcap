"""Paths, install receipts and install-method detection.

A *receipt* is a small JSON file written by the installer (``install.ps1`` /
``install.sh``) or shipped inside native packages. It lets ``chatcap update``
and ``chatcap uninstall`` know how Chatcap was installed without guessing.

Two receipt flavours exist:

* **user receipt** — ``install.json`` in the per-user config directory,
  written by the uv-based scripts (writable without admin).
* **native receipt** — ``install-receipt.json`` at the root of a fat package
  (the Setup.exe install dir or ``/opt/chatcap``), found by walking up from
  the imported package location.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

APP_DIR_NAME = "chatcap"
USER_RECEIPT_NAME = "install.json"
NATIVE_RECEIPT_NAME = "install-receipt.json"

# Install methods we know how to update/uninstall.
METHOD_UV_TOOL = "uv-tool"
METHOD_SETUP = "setup"
METHOD_DEB = "deb"
METHOD_PIPX = "pipx"
METHOD_PIP = "pip"
METHOD_SOURCE = "source"
METHOD_UNKNOWN = "unknown"


# --------------------------------------------------------------------------- #
# Directories
# --------------------------------------------------------------------------- #
def config_dir() -> Path:
    """Per-user configuration directory (receipt, logs, helper scripts)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_DIR_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_DIR_NAME


def data_dir() -> Path:
    """Per-user data directory (downloaded extension, caches)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_DIR_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_DIR_NAME


def receipt_path() -> Path:
    return config_dir() / USER_RECEIPT_NAME


def extension_data_dir() -> Path:
    return data_dir() / "extension"


def update_log_path() -> Path:
    return config_dir() / "update.log"


# --------------------------------------------------------------------------- #
# Receipt I/O
# --------------------------------------------------------------------------- #
def load_receipt() -> dict[str, Any] | None:
    """Load the user receipt, returning ``None`` when absent or unreadable."""
    path = receipt_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def save_receipt(data: dict[str, Any]) -> Path:
    """Atomically write the user receipt."""
    path = receipt_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": 1, **data}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    tmp.replace(path)
    return path


def load_native_receipt() -> tuple[dict[str, Any], Path] | None:
    """Find and load a native-package receipt by walking up from the package.

    Returns ``(receipt, receipt_file)`` or ``None``.
    """
    receipt_file = find_native_receipt()
    if receipt_file is None:
        return None
    try:
        data = json.loads(receipt_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data, receipt_file


def find_native_receipt() -> Path | None:
    """Walk up from the installed package looking for ``install-receipt.json``."""
    root = package_root()
    for directory in (root, *root.parents):
        candidate = directory / NATIVE_RECEIPT_NAME
        if candidate.is_file():
            return candidate
    return None


def package_root() -> Path:
    """Root of the Python package tree (the directory containing ``chatcap/``).

    For a normal install this is ``site-packages``; for a source checkout it
    is the repository root.
    """
    # chatcap/lifecycle/paths.py -> parents[0]=lifecycle, [1]=chatcap, [2]=root
    return Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- #
# Method detection
# --------------------------------------------------------------------------- #
def classify_environment(
    prefix: str,
    executable: str,
    *,
    tool_dir_env: str | None = None,
    package_root_path: Path | None = None,
    platform: str | None = None,
) -> str:
    """Pure classification helper (easy to unit test).

    ``prefix``/``executable`` are normalised to lower-case forward slashes.
    """
    plat = platform or sys.platform
    norm_prefix = prefix.replace("\\", "/").lower()
    norm_exe = executable.replace("\\", "/").lower()

    if tool_dir_env or "/uv/tools/" in norm_prefix or "/uv/tools/" in norm_exe:
        return METHOD_UV_TOOL
    if "/pipx/venvs/" in norm_prefix or "/pipx/venvs/" in norm_exe:
        return METHOD_PIPX

    root = package_root_path or package_root()
    if (root / "pyproject.toml").is_file() and (root / "chatcap").is_dir():
        return METHOD_SOURCE

    # A fat native package ships its own runtime under <root>/runtime.
    native = (
        find_native_receipt()
        if package_root_path is None
        else _native_receipt_near(root)
    )
    if native is not None:
        try:
            data = json.loads(native.read_text(encoding="utf-8"))
            method = str(data.get("method", "")).lower()
            if method in (METHOD_SETUP, METHOD_DEB):
                return method
        except (OSError, json.JSONDecodeError):
            pass
        return METHOD_DEB if plat.startswith("linux") else METHOD_SETUP

    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        return METHOD_PIP  # active virtual environment
    return METHOD_PIP


def _native_receipt_near(root: Path) -> Path | None:
    for directory in (root, *root.parents):
        candidate = directory / NATIVE_RECEIPT_NAME
        if candidate.is_file():
            return candidate
    return None


def detect_method() -> tuple[str, str | None, dict[str, Any] | None]:
    """Detect how Chatcap was installed.

    Returns ``(method, detail_path, receipt)`` where ``detail_path`` is the
    receipt file or environment prefix used for the decision, and receipt is
    the *user* receipt when present (native receipt is loaded separately by
    callers that need it).
    """
    user_receipt = load_receipt()
    if user_receipt and user_receipt.get("method"):
        return str(user_receipt["method"]), str(receipt_path()), user_receipt

    native = load_native_receipt()
    if native is not None:
        data, receipt_file = native
        method = str(data.get("method", "")).lower()
        if method not in (METHOD_SETUP, METHOD_DEB):
            method = METHOD_DEB if sys.platform.startswith("linux") else METHOD_SETUP
        return method, str(receipt_file), user_receipt

    method = classify_environment(
        sys.prefix,
        sys.executable,
        tool_dir_env=os.environ.get("UV_TOOL_DIR"),
    )
    return method, sys.prefix, user_receipt


def reconcile_receipt() -> None:
    """Keep the user receipt's version in sync with the running package.

    Called once from the CLI entry point. After ``chatcap update`` replaces
    the tool environment, the old receipt still carries the previous version;
    the first launch of the new code fixes it. Never raises.
    """
    try:
        from .. import __version__

        receipt = load_receipt()
        if not receipt:
            return
        if receipt.get("resolved_version") != __version__:
            receipt["resolved_version"] = __version__
            save_receipt(receipt)
    except Exception:
        # Receipt bookkeeping must never break the CLI.
        pass
