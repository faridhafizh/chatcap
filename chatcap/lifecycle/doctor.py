"""Environment diagnostics for ``chatcap doctor``."""

from __future__ import annotations

import importlib.metadata
import os
import platform
import shutil
import sys
from pathlib import Path

from .. import __version__
from . import paths, remote, runtime


def _package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not installed"
    except Exception:  # pragma: no cover - metadata corruption edge case
        return "unknown"


def _ffmpeg_version() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return "not found (optional)"
    try:
        import subprocess

        result = subprocess.run(
            [ffmpeg, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        first_line = (result.stdout or result.stderr).splitlines()[0]
        return first_line.strip() or ffmpeg
    except Exception:
        return ffmpeg


def _linux_gui_hint() -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        import PySide6  # noqa: F401
    except Exception:
        return (
            "PySide6 could not be imported. On Debian/Ubuntu install the Qt runtime:\n"
            "  sudo apt install libgl1 libegl1 libxkbcommon0 libdbus-1-3 "
            "libfontconfig1 libglib2.0-0 libxcb-cursor0 libx11-xcb1 libxcb1 "
            "libxi6 libxrender1 libxrandr2 libxfixes3"
        )
    return None


def collect_report(*, offline: bool = False) -> dict[str, object]:
    method, detail, receipt = paths.detect_method()
    uv_path = runtime.find_uv((receipt or {}).get("uv_path") if receipt else None)

    latest: str | None = None
    update_available = False
    if not offline:
        latest = remote.resolve_latest_tag()
        if latest:
            update_available = remote.is_newer(latest, __version__)

    shim = shutil.which("chatcap")
    return {
        "chatcap_version": __version__,
        "chatcap_file": str(Path(__file__).resolve()),
        "shim": shim or "not on PATH",
        "method": method,
        "method_detail": detail or "",
        "receipt": (
            str(paths.receipt_path()) if paths.receipt_path().exists() else "none"
        ),
        "receipt_data": receipt,
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "python_prefix": sys.prefix,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "packages": {
            "textual": _package_version("textual"),
            "rich": _package_version("rich"),
            "yt-dlp": _package_version("yt-dlp"),
            "yt-chat-downloader": _package_version("yt-chat-downloader"),
            "PySide6-Essentials": _package_version("PySide6-Essentials"),
            "python-dateutil": _package_version("python-dateutil"),
        },
        "uv_path": uv_path or "not found",
        "uv_version": runtime.uv_version(uv_path) if uv_path else None,
        "git": shutil.which("git") or "not found (optional)",
        "ffmpeg": _ffmpeg_version(),
        "latest_tag": latest,
        "update_available": update_available,
        "offline": offline,
        "gui_hint": _linux_gui_hint(),
        "path_has_local_bin": _local_bin_on_path(),
    }


def _local_bin_on_path() -> bool:
    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    home_bin = str(Path.home() / ".local" / "bin")
    return any(Path(d).resolve() == Path(home_bin).resolve() for d in path_dirs if d)


def render_report(report: dict[str, object]) -> None:
    from rich.console import Console
    from rich.table import Table

    console = Console()

    title = Table(title="Chatcap doctor", show_header=False, box=None, pad_edge=False)
    title.add_column(style="bold cyan")
    title.add_column()

    def add(label: str, value: object) -> None:
        title.add_row(label, str(value))

    add("Chatcap", f"[bold]{report['chatcap_version']}[/bold]")
    add("Module", report["chatcap_file"])
    add("`chatcap` shim", report["shim"])
    add("Install method", f"{report['method']} ({report['method_detail']})")
    add("Receipt", report["receipt"])
    add("Python", f"{report['python_version']} - {report['python_executable']}")
    add("Platform", f"{report['platform']} ({report['machine']})")
    console.print(title)

    packages = Table(title="Packages", show_header=True, header_style="bold magenta")
    packages.add_column("Package")
    packages.add_column("Version")
    for name, version in report["packages"].items():  # type: ignore[union-attr]
        packages.add_row(name, str(version))
    console.print(packages)

    tools = Table(title="External tools", show_header=True, header_style="bold magenta")
    tools.add_column("Tool")
    tools.add_column("Status")
    tools.add_row("uv", f"{report['uv_version'] or ''} {report['uv_path']}".strip())
    tools.add_row("git", str(report["git"]))
    tools.add_row("ffmpeg", str(report["ffmpeg"]))
    console.print(tools)

    if report["offline"]:
        console.print("[yellow]Version check skipped (--offline).[/yellow]")
    elif report["latest_tag"]:
        if report["update_available"]:
            console.print(
                f"[bold yellow]Update available: {report['chatcap_version']} -> "
                f"{report['latest_tag']}[/bold yellow] - run [bold]chatcap update[/bold]."
            )
        else:
            console.print(
                f"[green]Chatcap {report['chatcap_version']} is up to date "
                f"(latest {report['latest_tag']}).[/green]"
            )
    else:
        console.print("[yellow]Could not reach GitHub for a version check.[/yellow]")

    if report["method"] == "uv-tool" and not report["path_has_local_bin"]:
        console.print(
            "[yellow]~/.local/bin is not on PATH in this session. "
            "Restart your terminal, or run: uv tool update-shell[/yellow]"
        )

    if report["gui_hint"]:
        console.print(f"[yellow]{report['gui_hint']}[/yellow]")

    console.print(
        "\n[dim]If something is broken, include this output in an issue: "
        "https://github.com/faridhafizh/chatcap/issues[/dim]"
    )
