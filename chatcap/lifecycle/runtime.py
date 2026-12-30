"""Process/uv helpers for lifecycle commands.

The tricky part of self-updating a uv tool on Windows is file locking: the
running ``python.exe`` (and the tool venv) cannot be replaced while Chatcap is
alive. Full updates and uninstalls therefore spawn a *detached helper* that
waits for the current process to exit, then runs the uv command and writes a
log. Pure-Python dependency refreshes (``--yt-dlp-only``) can run inline
because no interpreter binary is replaced.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from . import remote
from .paths import update_log_path


# --------------------------------------------------------------------------- #
# uv discovery
# --------------------------------------------------------------------------- #
def find_uv(receipt_uv_path: str | None = None) -> str | None:
    """Locate the uv executable: receipt → PATH → common install locations."""
    if receipt_uv_path:
        candidate = Path(receipt_uv_path)
        if candidate.is_file():
            return str(candidate)

    on_path = shutil.which("uv")
    if on_path:
        return on_path

    home = Path.home()
    if sys.platform == "win32":
        candidates = [
            home / ".local" / "bin" / "uv.exe",
            home / ".cargo" / "bin" / "uv.exe",
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Microsoft"
            / "WinGet"
            / "Links"
            / "uv.exe",
            Path(os.environ.get("USERPROFILE", str(home)))
            / ".cargo"
            / "bin"
            / "uv.exe",
        ]
    else:
        candidates = [
            home / ".local" / "bin" / "uv",
            home / ".cargo" / "bin" / "uv",
            Path("/usr/local/bin/uv"),
            Path("/opt/homebrew/bin/uv"),
        ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def uv_version(uv_path: str) -> str | None:
    try:
        result = subprocess.run(
            [uv_path, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


# --------------------------------------------------------------------------- #
# Command builders
# --------------------------------------------------------------------------- #
def tool_install_command(
    uv_path: str,
    source: str,
    *,
    python_version: str = remote.DEFAULT_PYTHON,
    gui: bool = True,
    force: bool = True,
) -> list[str]:
    """Build the canonical ``uv tool install`` command.

    ``source`` may be a local directory/wheel or a GitHub archive URL. GUI
    dependencies are added with ``--with`` (equivalent to the ``[gui]`` extra
    but robust against PEP 508 extras-in-URL parsing differences).
    """
    command = [uv_path, "tool", "install"]
    if force:
        command.append("--force")
    command += ["--python", python_version]
    if gui:
        command += ["--with", remote.GUI_REQUIREMENT]
    command.append(source)
    return command


def scraper_upgrade_command(uv_path: str, python_executable: str) -> list[str]:
    """Upgrade the fast-moving YouTube scraper libraries in the current env."""
    return [
        uv_path,
        "pip",
        "install",
        "--python",
        python_executable,
        "--upgrade",
        "yt-dlp",
        "yt-chat-downloader",
    ]


def tool_uninstall_command(uv_path: str) -> list[str]:
    return [uv_path, "tool", "uninstall", "chatcap"]


def run_inherited(command: Sequence[str]) -> int:
    """Run a command with stdio attached to the current terminal."""
    try:
        return subprocess.run(list(command), check=False).returncode
    except OSError as exc:
        print(f"error: failed to run {command[0]!r}: {exc}", file=sys.stderr)
        return 127


# --------------------------------------------------------------------------- #
# Detached helpers
# --------------------------------------------------------------------------- #
def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _write_windows_helper(commands: list[list[str]], *, wait_pid: int) -> Path:
    """Write a hidden PowerShell helper that waits for ``wait_pid`` then runs."""
    log = update_log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "$ErrorActionPreference = 'Continue'",
        f"$log = {_ps_quote(str(log))}",
        f"$targetPid = {wait_pid}",
        "function Write-HelperLog($msg) {",
        '  $line = "$(Get-Date -Format o) $msg"',
        "  Add-Content -Path $log -Value $line -Encoding UTF8",
        "}",
        'Write-HelperLog "helper started; waiting for PID $targetPid"',
        "try { Wait-Process -Id $targetPid -ErrorAction Stop } catch {",
        "  Write-HelperLog 'target process already exited'",
        "}",
        "Start-Sleep -Milliseconds 700",
    ]
    for command in commands:
        lines += [
            f"Write-HelperLog ('running: ' + {_ps_quote(' '.join(command))})",
            f"& {_ps_quote(command[0])} {' '.join(_ps_quote(p) for p in command[1:])} *>> $log",
            'Write-HelperLog "command exited with $LASTEXITCODE"',
            "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
        ]
    lines.append("Write-HelperLog 'helper finished'")

    helper = Path(tempfile.gettempdir()) / f"chatcap-helper-{os.getpid()}.ps1"
    helper.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return helper


def _write_unix_helper(commands: list[list[str]], *, wait_pid: int) -> Path:
    log = update_log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "#!/usr/bin/env bash",
        "set -u",
        f"LOG={_sh_quote(str(log))}",
        f"TARGET_PID={wait_pid}",
        'echo "$(date -Iseconds) helper started; waiting for PID $TARGET_PID" >> "$LOG"',
        'while kill -0 "$TARGET_PID" 2>/dev/null; do sleep 0.5; done',
        "sleep 0.5",
    ]
    for command in commands:
        lines.append("{")
        lines.append("  " + " ".join(_sh_quote(part) for part in command))
        lines.append('} >> "$LOG" 2>&1')
        lines.append("status=$?")
        lines.append('echo "command exited with $status" >> "$LOG"')
        lines.append('if [ "$status" -ne 0 ]; then exit "$status"; fi')
    lines.append('echo "helper finished" >> "$LOG"')

    helper = Path(tempfile.gettempdir()) / f"chatcap-helper-{os.getpid()}.sh"
    helper.write_text("\n".join(lines) + "\n", encoding="utf-8")
    helper.chmod(0o700)
    return helper


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def spawn_detached(commands: list[list[str]]) -> Path:
    """Spawn ``commands`` sequentially after this process exits.

    Returns the helper script path (useful for tests/messages).
    """
    pid = os.getpid()
    if sys.platform == "win32":
        helper = _write_windows_helper(commands, wait_pid=pid)
        creationflags = 0
        creationflags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        creationflags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(helper),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
    else:
        helper = _write_unix_helper(commands, wait_pid=pid)
        subprocess.Popen(
            ["bash", str(helper)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    return helper
