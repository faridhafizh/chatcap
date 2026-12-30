"""Implementations of the ``chatcap`` lifecycle subcommands."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .. import __version__
from . import doctor, extension_assets, paths, remote, runtime

_TAG_LIKE_RE = re.compile(r"^v?\d+\.\d+\.\d+$")
_RELEASES_URL = f"{remote.GITHUB_URL}/{remote.REPO_SLUG}/releases"


# --------------------------------------------------------------------------- #
# Small print helpers
# --------------------------------------------------------------------------- #
def _info(message: str) -> None:
    print(message)


def _warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def _error(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)


def _confirm(question: str, *, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        _error("refusing to continue without --yes in a non-interactive shell.")
        return False
    try:
        from rich.prompt import Confirm

        return Confirm.ask(question, default=False)
    except Exception:
        answer = input(f"{question} [y/N] ").strip().lower()
        return answer in ("y", "yes")


# --------------------------------------------------------------------------- #
# version
# --------------------------------------------------------------------------- #
def version_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chatcap version",
        description="Print the installed Chatcap version.",
    )
    parser.parse_args(argv or [])
    print(f"chatcap {__version__}")
    return 0


# --------------------------------------------------------------------------- #
# doctor
# --------------------------------------------------------------------------- #
def doctor_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chatcap doctor",
        description="Show versions, install health and update status.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip the GitHub version check.",
    )
    args = parser.parse_args(argv or [])

    report = doctor.collect_report(offline=args.offline)
    doctor.render_report(report)

    packages = report["packages"]
    missing = [
        name
        for name in ("yt-dlp", "yt-chat-downloader")
        if packages.get(name) == "not installed"
    ]
    if missing:
        _warn(
            "missing required package(s): "
            + ", ".join(missing)
            + " - run 'chatcap update'."
        )
        return 1
    return 0


# --------------------------------------------------------------------------- #
# update
# --------------------------------------------------------------------------- #
def update_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chatcap update",
        description="Update Chatcap (and the YouTube scraper libraries).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only check for a newer version; exit 2 when an update is available.",
    )
    parser.add_argument(
        "--edge",
        action="store_true",
        help="Install the latest main branch instead of the latest release.",
    )
    parser.add_argument(
        "--version",
        dest="ref",
        metavar="REF",
        default=None,
        help="Install a specific tag or branch, e.g. v0.4.0 or main.",
    )
    parser.add_argument(
        "--yt-dlp-only",
        action="store_true",
        help="Only upgrade yt-dlp and yt-chat-downloader in the current environment.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reinstall even when already on the latest version.",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Do not prompt (Setup.exe installs run silently).",
    )
    parser.add_argument(
        "--source",
        default=None,
        help=argparse.SUPPRESS,  # local path/URL override for testing and offline installs
    )
    args = parser.parse_args(argv or [])

    method, detail, receipt = paths.detect_method()
    receipt = receipt or {}

    if args.yt_dlp_only:
        return _update_scrapers(method)

    ref, channel, latest_tag = remote.resolve_target_ref(
        __version__, ref=args.ref, edge=args.edge
    )

    if args.check:
        if args.ref or args.edge:
            _info(f"Target: {ref} ({channel}).")
            return 0
        if latest_tag is None:
            _info(
                f"chatcap {__version__} - no GitHub releases found yet; "
                "the stable channel falls back to the main branch."
            )
            return 0
        if remote.is_newer(latest_tag, __version__):
            _info(
                f"Update available: chatcap {__version__} -> {remote.version_from_tag(latest_tag)} "
                f"({latest_tag}). Run: chatcap update"
            )
            return 2
        _info(f"chatcap {__version__} is up to date (latest {latest_tag}).")
        return 0

    if (
        latest_tag is not None
        and not args.force
        and not remote.is_newer(latest_tag, __version__)
    ):
        _info(f"chatcap {__version__} is already up to date ({latest_tag}).")
        return 0

    target_label = ref
    _info(f"Updating chatcap to {target_label} ({channel}) via {method}...")

    if method == paths.METHOD_UV_TOOL:
        return _update_uv_tool(receipt, ref, channel, source=args.source)
    if method == paths.METHOD_SETUP:
        return _update_setup(ref, channel, assume_yes=args.yes)
    if method == paths.METHOD_DEB:
        return _update_deb(ref, channel)
    if method == paths.METHOD_PIPX:
        _print_pipx_update(ref, receipt)
        return 0
    if method == paths.METHOD_SOURCE:
        _print_source_update(detail)
        return 0
    return _update_pip(receipt, ref)


def _save_updated_receipt(
    receipt: dict, *, ref: str, channel: str, source: str | None
) -> None:
    data = dict(receipt or {})
    data.setdefault("method", paths.METHOD_UV_TOOL)
    data["channel"] = channel
    data["requested_ref"] = ref
    if source:
        data["source"] = source
    paths.save_receipt(data)


def _update_uv_tool(
    receipt: dict, ref: str, channel: str, *, source: str | None = None
) -> int:
    uv_path = runtime.find_uv(receipt.get("uv_path"))
    if not uv_path:
        _error(
            "uv was not found. Re-run the installer script (install.ps1 / install.sh) "
            "to repair the installation, or run: chatcap doctor"
        )
        return 1

    gui = bool(receipt.get("gui", True))
    python_version = str(receipt.get("python") or remote.DEFAULT_PYTHON)
    spec_source = source or remote.archive_url(ref)
    command = runtime.tool_install_command(
        uv_path, spec_source, python_version=python_version, gui=gui
    )
    _save_updated_receipt(
        receipt,
        ref=ref,
        channel=channel,
        source=source if source else None,
    )
    helper = runtime.spawn_detached([command])
    log = paths.update_log_path()
    _info(
        "The update is running in the background (it waits for this window to close)."
    )
    _info(f"Helper: {helper}")
    _info(f"Log:    {log}")
    _info("Reopen your terminal in a few seconds and run: chatcap --version")
    return 0


def _setup_target_version(ref: str, channel: str) -> tuple[str, str] | None:
    """Return ``(tag, version)`` for a release-tag target, else ``None``."""
    if channel == "edge" and not _TAG_LIKE_RE.match(ref):
        return None
    version = remote.version_from_tag(ref)
    tag = ref if ref.startswith("v") else f"v{version}"
    return tag, version


def _download_verified(tag: str, asset_name: str) -> tuple[Path, bool]:
    """Download a release asset and verify it against SHA256SUMS.txt.

    Returns ``(path, verified)``. Raises ``remote.RemoteError`` on failure and
    ``ValueError`` when a checksum is present but does not match.
    """
    url = remote.release_asset_url(tag, asset_name)
    destination = Path(tempfile.mkdtemp(prefix="chatcap-update-")) / asset_name
    _info(f"Downloading {url}")
    remote.download(url, destination)

    verified = False
    try:
        checksums = remote.fetch_release_checksums(tag)
    except remote.RemoteError:
        checksums = {}
    expected = checksums.get(asset_name)
    if expected:
        if not remote.verify_checksum(destination, expected):
            destination.unlink(missing_ok=True)
            raise ValueError(f"SHA-256 mismatch for {asset_name}; download discarded.")
        verified = True
    return destination, verified


def _update_setup(ref: str, channel: str, *, assume_yes: bool) -> int:
    target = _setup_target_version(ref, channel)
    if target is None:
        _error(
            "Setup.exe installs can only update from release tags. "
            "Run 'chatcap update' without --edge, or download an installer from "
            f"{_RELEASES_URL}."
        )
        return 1
    tag, version = target
    asset = remote.setup_asset_name(version)
    try:
        installer, verified = _download_verified(tag, asset)
    except (remote.RemoteError, ValueError) as exc:
        _error(str(exc))
        return 1

    if not verified:
        _warn("SHA256SUMS.txt not available; skipping checksum verification.")
    _info(f"Running {installer}")
    command = [str(installer)]
    if assume_yes:
        command += ["/VERYSILENT", "/NORESTART"]
    try:
        subprocess.Popen(command, close_fds=True)
    except OSError as exc:
        _error(f"Could not start the installer: {exc}")
        return 1
    _info("Follow the installer wizard. Chatcap will restart on the new version.")
    return 0


def _update_deb(ref: str, channel: str) -> int:
    target = _setup_target_version(ref, channel)
    if target is None:
        _error(
            "The .deb package can only update from release tags. "
            f"Download the latest package from {_RELEASES_URL}."
        )
        return 1
    tag, version = target
    asset = remote.deb_asset_name(version)
    try:
        package, verified = _download_verified(tag, asset)
    except (remote.RemoteError, ValueError) as exc:
        _error(str(exc))
        return 1

    if not verified:
        _warn("SHA256SUMS.txt not available; skipping checksum verification.")

    apt = shutil.which("apt-get")
    if apt is None:
        _info(f"Downloaded {package}. Install it with: sudo dpkg -i {package}")
        return 0

    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    if is_root:
        command = [apt, "install", "-y", str(package)]
    else:
        sudo = shutil.which("sudo")
        if sudo is None:
            _info(f"sudo is not available. As root run: apt-get install -y {package}")
            return 1
        command = [sudo, apt, "install", "-y", str(package)]
    _info("Installing the update (sudo may ask for your password)...")
    code = runtime.run_inherited(command)
    if code == 0:
        _info(f"Updated to chatcap {version}. Restart any running chatcap session.")
    else:
        _error(f"apt-get exited with code {code}.")
    return code


def _print_pipx_update(ref: str, receipt: dict) -> None:
    source = remote.archive_url(ref)
    gui = "[gui]" if receipt.get("gui", True) else ""
    _info("pipx install detected. Run:")
    _info(f'  pipx install --force "chatcap{gui} @ {source}"')
    _info("  pipx runpip chatcap install -U yt-dlp yt-chat-downloader")


def _print_source_update(root: str | None) -> None:
    _info("This is a source/editable install, so it is not self-updated. Run:")
    if root:
        _info(f"  cd {root}")
    _info('  git pull && python -m pip install -e ".[gui,dev]"')


def _update_pip(receipt: dict, ref: str) -> int:
    source = remote.archive_url(ref)
    gui = "[gui]" if receipt.get("gui", True) else ""
    spec = f"chatcap{gui} @ {source}"
    command = [sys.executable, "-m", "pip", "install", "--upgrade", spec]
    _info("Updating the current Python environment with pip...")
    code = runtime.run_inherited(command)
    if code != 0:
        _info("If pip could not update this environment, run manually:")
        _info(f'  pip install --upgrade "{spec}"')
    return code


def _update_scrapers(method: str) -> int:
    uv_path = runtime.find_uv()
    if uv_path and method == paths.METHOD_UV_TOOL:
        command = runtime.scraper_upgrade_command(uv_path, sys.executable)
    else:
        command = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "yt-dlp",
            "yt-chat-downloader",
        ]
    _info("Upgrading yt-dlp and yt-chat-downloader...")
    code = runtime.run_inherited(command)
    if code != 0:
        _error(
            f"Upgrade failed (exit {code}). "
            "On system packages you may need: sudo chatcap update --yt-dlp-only"
        )
        return code
    _info("Scraper libraries updated. Restart any running chatcap session.")
    return 0


# --------------------------------------------------------------------------- #
# uninstall
# --------------------------------------------------------------------------- #
def _remove_dir_command(path: Path) -> list[str]:
    if sys.platform == "win32":
        target = str(path).replace("'", "''")
        return [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            f"Remove-Item -LiteralPath '{target}' -Recurse -Force -ErrorAction SilentlyContinue",
        ]
    return ["rm", "-rf", str(path)]


def uninstall_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chatcap uninstall",
        description=(
            "Remove the Chatcap installation. Script installs prompt for the extension "
            "and optional capture files in an interactive terminal."
        ),
    )
    parser.add_argument(
        "-y", "--yes", action="store_true", help="Do not ask for confirmation."
    )
    parser.add_argument(
        "--purge",
        action="store_true",
        help="Also remove the managed extension (and package-specific data where applicable).",
    )
    args = parser.parse_args(argv or [])

    method, detail, receipt = paths.detect_method()
    if method == paths.METHOD_SOURCE:
        _info(
            "This is a source checkout; nothing was installed system-wide by Chatcap. "
            "Remove the cloned folder and run: pip uninstall chatcap"
        )
        return 0

    if not _confirm(
        f"Remove the chatcap installation ({method})? Capture files are not touched.",
        assume_yes=args.yes,
    ):
        _info("Cancelled.")
        return 0

    capture_files: list[Path] = []
    if method == paths.METHOD_UV_TOOL and not args.yes and sys.stdin.isatty():
        if not args.purge:
            args.purge = _confirm(
                "Also remove the managed Chatcap browser extension?",
                assume_yes=False,
            )
        if _confirm("Select saved capture files to delete?", assume_yes=False):
            _info(
                "Enter one JSON, SQLite or DB capture path per line. Enter a blank line to finish."
            )
            while True:
                try:
                    value = input("Capture path: ").strip().strip('"')
                except (EOFError, KeyboardInterrupt):
                    _info("Capture deletion cancelled.")
                    capture_files.clear()
                    break
                if not value:
                    break
                candidate = Path(value).expanduser().resolve()
                if not candidate.is_file() or candidate.suffix.lower() not in {
                    ".json",
                    ".sqlite",
                    ".sqlite3",
                    ".db",
                }:
                    _warn("Choose an existing JSON, SQLite or DB file.")
                    continue
                if candidate not in capture_files:
                    capture_files.append(candidate)
            if capture_files:
                for candidate in capture_files:
                    _info(f"  {candidate}")
                if not _confirm("Delete these files permanently?", assume_yes=False):
                    capture_files.clear()

    if method == paths.METHOD_UV_TOOL:
        result = _uninstall_uv_tool(receipt or {}, purge=args.purge)
        if result == 0:
            for candidate in capture_files:
                try:
                    candidate.unlink()
                except OSError as exc:
                    _warn(f"Could not delete {candidate}: {exc}")
                    result = 1
        return result
    if method == paths.METHOD_SETUP:
        return _uninstall_setup(receipt or {}, assume_yes=args.yes, purge=args.purge)
    if method == paths.METHOD_DEB:
        return _uninstall_deb(purge=args.purge)
    if method == paths.METHOD_PIPX:
        _info("pipx install detected. Run: pipx uninstall chatcap")
        return 0
    return runtime.run_inherited(
        [sys.executable, "-m", "pip", "uninstall", "-y", "chatcap"]
    )


def _uninstall_uv_tool(receipt: dict, *, purge: bool) -> int:
    uv_path = runtime.find_uv(receipt.get("uv_path"))
    if not uv_path:
        _error("uv was not found; cannot remove the uv tool automatically.")
        return 1
    commands = [runtime.tool_uninstall_command(uv_path)]
    receipt_path = paths.receipt_path()
    if sys.platform == "win32":
        target = str(receipt_path).replace("'", "''")
        commands.append(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                f"if (Test-Path -LiteralPath '{target}') {{ Remove-Item -LiteralPath '{target}' -Force -ErrorAction Stop }}",
            ]
        )
    else:
        commands.append(["rm", "-f", str(receipt_path)])
    if purge:
        commands.append(_remove_dir_command(paths.extension_data_dir()))
    helper = runtime.spawn_detached(commands)
    _info("Uninstall is running in the background (it waits for this window to close).")
    _info(f"Helper: {helper}")
    return 0


def _find_inno_uninstaller() -> Path | None:
    candidates: list[Path] = []
    receipt = paths.load_native_receipt()
    if receipt:
        data, _ = receipt
        if data.get("uninstaller"):
            candidates.append(Path(str(data["uninstaller"])))
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        candidates.append(Path(local) / "Programs" / "Chatcap" / "unins000.exe")
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
            ) as uninstall_root:
                index = 0
                while True:
                    try:
                        subkey_name = winreg.EnumKey(uninstall_root, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(uninstall_root, subkey_name) as subkey:
                            display_name, _ = winreg.QueryValueEx(subkey, "DisplayName")
                            if str(display_name).strip().lower() == "chatcap":
                                uninstall_string, _ = winreg.QueryValueEx(
                                    subkey, "UninstallString"
                                )
                                if uninstall_string:
                                    candidates.insert(
                                        0, Path(str(uninstall_string).strip('"'))
                                    )
                    except OSError:
                        continue
        except OSError:
            pass
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _uninstall_setup(receipt: dict, *, assume_yes: bool, purge: bool) -> int:
    uninstaller = _find_inno_uninstaller()
    if uninstaller is None:
        _error(
            "Could not find the Chatcap uninstaller. Open Windows Settings -> "
            "Installed apps and uninstall Chatcap from there."
        )
        return 1
    command = [str(uninstaller)]
    if assume_yes:
        command.append("/VERYSILENT")
    try:
        subprocess.Popen(command, close_fds=True)
    except OSError as exc:
        _error(f"Could not start the uninstaller: {exc}")
        return 1
    if purge:
        shutil.rmtree(paths.config_dir(), ignore_errors=True)
        shutil.rmtree(paths.data_dir(), ignore_errors=True)
    _info("The uninstaller was started. Follow its prompts to finish removing Chatcap.")
    return 0


def _uninstall_deb(*, purge: bool) -> int:
    apt = shutil.which("apt-get")
    if apt is None:
        _info(
            "Run: sudo dpkg --purge chatcap"
            if purge
            else "Run: sudo dpkg --remove chatcap"
        )
        return 0
    action = "purge" if purge else "remove"
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    if is_root:
        command = [apt, action, "-y", "chatcap"]
    else:
        sudo = shutil.which("sudo")
        if sudo is None:
            _info(f"sudo is not available. As root run: apt-get {action} -y chatcap")
            return 1
        command = [sudo, apt, action, "-y", "chatcap"]
    return runtime.run_inherited(command)


# --------------------------------------------------------------------------- #
# extension
# --------------------------------------------------------------------------- #
def extension_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chatcap extension",
        description=(
            "Locate (or download) the Chatcap browser extension and show how "
            "to load it unpacked in Chrome/Edge."
        ),
    )
    parser.add_argument(
        "--path", action="store_true", help="Print only the extension folder path."
    )
    parser.add_argument(
        "--open", action="store_true", help="Open the extension folder."
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Re-download the managed copy of the extension.",
    )
    args = parser.parse_args(argv or [])

    try:
        folder, source = extension_assets.ensure_extension(update=args.update)
    except (RuntimeError, remote.RemoteError) as exc:
        _error(str(exc))
        return 1

    if args.path:
        print(folder)
        return 0

    manifest_version = "?"
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        manifest_version = str(manifest.get("version", "?"))
    except (OSError, json.JSONDecodeError):
        pass

    _info(f"Chatcap browser extension {manifest_version} ({source})")
    _info(f"Folder: {folder}")
    if source == "dev" and args.update:
        _info("Source checkout detected; use 'git pull' to update the extension.")
    _info("")
    _info("Load it unpacked:")
    _info(
        "  1. Open chrome://extensions (or edge://extensions) and enable Developer mode"
    )
    _info("  2. Click 'Load unpacked'")
    _info("  3. Select the folder printed above")
    _info("  4. Open a YouTube video, click the Chatcap icon, then Start capture")

    if args.open:
        _open_folder(folder)
    return 0


def _open_folder(folder: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
            return
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        if shutil.which(opener):
            subprocess.Popen([opener, str(folder)], close_fds=True)
    except OSError:
        pass
