#!/usr/bin/env python3
"""Stage a relocatable Chatcap application directory for native installers.

The staged folder is what ``Setup.exe`` and the ``.deb`` package ship:

    build/stage/
      runtime/            relocatable Python + all dependencies (incl. PySide6)
      bin/chatcap         launcher (cmd on Windows, POSIX shell elsewhere)
      bin/chatcap-gui     GUI launcher
      extension/          browser extension (unpacked)
      install-receipt.json
      LICENSE

Run on the *target* OS (PySide6 wheels are platform specific):

    python packaging/stage.py --version 0.4.0 --method setup \
        --wheel dist/chatcap-0.4.0-py3-none-any.whl --out build/stage
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUI_REQ = "PySide6-Essentials>=6.6"
WINDOWS = sys.platform == "win32"

WINDOWS_CMD = (
    "@echo off\n" "setlocal\n" '"%~dp0..\\runtime\\python.exe" -m chatcap %*\n'
)
WINDOWS_GUI_CMD = (
    "@echo off\n" 'start "" "%~dp0..\\runtime\\pythonw.exe" -m chatcap.gui %*\n'
)

UNIX_WRAPPER_TEMPLATE = """#!/bin/sh
SELF="$0"
while [ -L "$SELF" ]; do
  DIR="$(cd -P "$(dirname "$SELF")" && pwd)"
  SELF="$(readlink "$SELF")"
  case "$SELF" in /*) ;; *) SELF="$DIR/$SELF" ;; esac
done
BIN_DIR="$(cd -P "$(dirname "$SELF")" && pwd)"
exec "$BIN_DIR/../runtime/bin/python" -m {module} "$@"
"""

IGNORE_RUNTIME = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
IGNORE_EXTENSION = shutil.ignore_patterns("node_modules", "tests", ".git", "*.test.js")


def find_uv() -> str | None:
    env_uv = os.environ.get("UV")
    if env_uv and Path(env_uv).is_file():
        return env_uv
    on_path = shutil.which("uv")
    if on_path:
        return on_path
    home = Path.home()
    candidates = (
        [home / ".local" / "bin" / "uv.exe", home / ".cargo" / "bin" / "uv.exe"]
        if WINDOWS
        else [
            home / ".local" / "bin" / "uv",
            home / ".cargo" / "bin" / "uv",
            Path("/usr/local/bin/uv"),
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def run(command: list[str]) -> int:
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run(command, check=True).returncode


def capture(command: list[str]) -> str:
    print("+", " ".join(str(part) for part in command), flush=True)
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _python_prefix(python_exe: Path) -> Path:
    return python_exe.parent if WINDOWS else python_exe.parent.parent


def _runtime_python(runtime_dir: Path) -> Path:
    return runtime_dir / ("python.exe" if WINDOWS else "bin/python")


def _copy_runtime(prefix: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(
        prefix,
        destination,
        ignore=IGNORE_RUNTIME,
        symlinks=not WINDOWS,
    )


def _write_wrappers(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        (bin_dir / "chatcap.cmd").write_text(
            WINDOWS_CMD, encoding="utf-8", newline="\r\n"
        )
        (bin_dir / "chatcap-gui.cmd").write_text(
            WINDOWS_GUI_CMD, encoding="utf-8", newline="\r\n"
        )
        return
    for name, module in (("chatcap", "chatcap"), ("chatcap-gui", "chatcap.gui")):
        target = bin_dir / name
        target.write_text(
            UNIX_WRAPPER_TEMPLATE.format(module=module), encoding="utf-8", newline="\n"
        )
        target.chmod(0o755)


def _dir_size(path: Path) -> int:
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def stage(
    version: str, method: str, wheel: Path, out_dir: Path, python_version: str
) -> Path:
    uv = find_uv()
    if not uv:
        raise SystemExit(
            "error: uv was not found. Install uv first (https://docs.astral.sh/uv/)."
        )
    if not wheel.is_file():
        raise SystemExit(f"error: wheel not found: {wheel}")

    run([uv, "python", "install", python_version])
    # Require a uv-managed (python-build-standalone) build: those are
    # relocatable, unlike distro/hosted-toolcache interpreters.
    python_exe = Path(
        capture([uv, "python", "find", "--managed-python", python_version])
    )
    if not python_exe.is_file():
        raise SystemExit(
            f"error: could not locate Python {python_version} ({python_exe})"
        )
    prefix = _python_prefix(python_exe)
    print(f"Python {python_version}: {python_exe}")
    print(f"Prefix: {prefix}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    runtime_dir = out_dir / "runtime"
    print("Copying Python runtime...")
    _copy_runtime(prefix, runtime_dir)

    runtime_python = _runtime_python(runtime_dir)
    if not runtime_python.is_file():
        raise SystemExit(f"error: runtime python missing after copy: {runtime_python}")

    print("Installing chatcap wheel + GUI dependencies into the runtime...")
    run(
        [
            uv,
            "pip",
            "install",
            "--python",
            str(runtime_python),
            "--break-system-packages",
            str(wheel.resolve()),
            GUI_REQ,
        ]
    )

    _write_wrappers(out_dir / "bin")

    extension_src = ROOT / "extension"
    if extension_src.is_dir():
        shutil.copytree(
            extension_src,
            out_dir / "extension",
            ignore=IGNORE_EXTENSION,
            dirs_exist_ok=True,
        )

    for extra_file in ("LICENSE", "README.md"):
        source = ROOT / extra_file
        if source.is_file():
            shutil.copy2(source, out_dir / extra_file)

    receipt = {
        "schema": 1,
        "method": method,
        "channel": "stable",
        "requested_ref": f"v{version}",
        "resolved_version": version,
        "gui": True,
        "python": python_version,
        "source": "native",
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / "install-receipt.json").write_text(
        json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
    )

    size_mb = _dir_size(out_dir) / (1024 * 1024)
    print(f"Staged {out_dir} ({size_mb:.1f} MiB) for method={method} version={version}")
    return out_dir


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage a relocatable Chatcap app directory."
    )
    parser.add_argument("--version", required=True, help="package version, e.g. 0.4.0")
    parser.add_argument("--method", required=True, choices=("setup", "deb"))
    parser.add_argument(
        "--wheel",
        required=True,
        type=Path,
        help="path to chatcap-<ver>-py3-none-any.whl",
    )
    parser.add_argument("--out", default=ROOT / "build" / "stage", type=Path)
    parser.add_argument("--python", dest="python_version", default="3.12")
    args = parser.parse_args()
    try:
        stage(args.version, args.method, args.wheel, args.out, args.python_version)
    except subprocess.CalledProcessError as exc:
        print(f"error: command failed with exit code {exc.returncode}", file=sys.stderr)
        return exc.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
