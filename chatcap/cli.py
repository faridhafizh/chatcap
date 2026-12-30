"""Command-line entry point for Chatcap.

Run with ``python -m chatcap URL`` or ``python main.py URL``.
Install dependencies with ``pip install -e .``.

Subcommands:
    chatcap analyze <saved.json>   Offline analytics over saved chat JSON/DB.
    chatcap watch <url>            Poll a channel/live URL and auto-capture.
    chatcap db <list|export|query> Inspect/export SQLite captures.
    chatcap export <file>          Export saved JSON to CSV/MD/HTML.
    chatcap update                 Update Chatcap and the scraper libraries.
    chatcap uninstall              Remove the managed installation.
    chatcap doctor                 Show install/version diagnostics.
    chatcap extension              Locate/load the browser extension.
    chatcap version                Print the installed version (also --version).
"""

import argparse
import sys
from pathlib import Path

from . import __version__


def _read_batch_file(path: str) -> list[str]:
    """Read URLs from a batch file (one per line, # comments ignored)."""
    urls = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def _deduplicate_urls(urls: list[str]) -> list[str]:
    """Remove duplicate video IDs while preserving order."""
    from .downloader import _Downloader

    dl = _Downloader()
    seen: set[str] = set()
    result = []
    for url in urls:
        vid = dl.extract_video_id(url)
        if vid and vid not in seen:
            seen.add(vid)
            result.append(url)
    return result


def main() -> None:
    # Keep the install receipt's version in sync after a self-update (never raises).
    from .lifecycle.paths import reconcile_receipt

    reconcile_receipt()

    # Lifecycle commands and the global version flag stay dependency-light and
    # are dispatched before the heavier TUI/parser imports.
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-V", "version"):
        from .lifecycle.commands import version_main

        version_args = sys.argv[2:] if sys.argv[1] == "version" else []
        raise SystemExit(version_main(version_args))
    if len(sys.argv) > 1 and sys.argv[1] == "update":
        from .lifecycle.commands import update_main

        raise SystemExit(update_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "uninstall":
        from .lifecycle.commands import uninstall_main

        raise SystemExit(uninstall_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "doctor":
        from .lifecycle.commands import doctor_main

        raise SystemExit(doctor_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "extension":
        from .lifecycle.commands import extension_main

        raise SystemExit(extension_main(sys.argv[2:]))

    # ``chatcap --gui`` / ``chatcap gui`` — Windows desktop GUI (PySide6/PyQt6).
    if "--gui" in sys.argv[1:] or (len(sys.argv) > 1 and sys.argv[1] == "gui"):
        from .gui import main as gui_main

        raise SystemExit(gui_main([a for a in sys.argv[2:] if a != "--gui"]))

    # ``chatcap analyze <file>`` — offline analytics, no capture needed.
    if len(sys.argv) > 1 and sys.argv[1] == "analyze":
        from .analytics import analyze_main

        raise SystemExit(analyze_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "db":
        from .db_cli import db_main

        raise SystemExit(db_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "watch":
        from .watch import watch_main

        raise SystemExit(watch_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "export":
        export_parser = argparse.ArgumentParser(
            description="Export a saved Chatcap JSON array."
        )
        export_parser.add_argument("file")
        export_parser.add_argument(
            "--format", choices=("json", "csv", "md", "html"), required=True
        )
        export_parser.add_argument("-o", "--output")
        export_parser.add_argument("--anonymize", action="store_true")
        export_args = export_parser.parse_args(sys.argv[2:])
        from pathlib import Path

        from .analytics.loading import iter_messages
        from .exporters import export_messages, iter_anonymized

        messages = iter_messages(export_args.file)
        if export_args.anonymize:
            messages = iter_anonymized(messages)
        output = export_args.output or str(
            Path(export_args.file).with_suffix(f".{export_args.format}")
        )
        try:
            export_messages(messages, output, export_args.format)
        except ValueError as e:
            export_parser.error(str(e))
        print(output)
        return

    from .app import ChatcapApp

    if len(sys.argv) == 1:
        from .launcher import run_launcher

        config = run_launcher()
        if config is None:
            return
        ChatcapApp(**config).run()
        return

    parser = argparse.ArgumentParser(
        description="Chatcap — capture YouTube live chat and comments."
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"chatcap {__version__}",
    )
    parser.add_argument(
        "video_urls",
        nargs="*",
        help="YouTube video URL(s) (e.g. https://www.youtube.com/watch?v=VIDEO_ID)",
    )
    parser.add_argument(
        "--batch",
        "-b",
        dest="batch_file",
        default=None,
        help="File containing URLs (one per line). Lines starting with # are ignored.",
    )
    parser.add_argument(
        "--comment",
        "--comments",
        dest="comment",
        action="store_true",
        help="Scrape ALL regular comments (including replies) of the video or of an "
        "ended live stream, instead of streaming the live chat.",
    )
    parser.add_argument(
        "--mode",
        dest="mode",
        choices=("auto", "live", "comments"),
        default="auto",
        help="Capture mode: auto-detect from the video (default), stream live "
        "chat/replay, or scrape comments. Shorts auto-detect to comments.",
    )
    parser.add_argument(
        "--no-fallback",
        dest="auto_fallback",
        action="store_false",
        help="Do not fall back to the other mode when the chosen one is "
        "unavailable (e.g. no live chat on a Shorts).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output JSON file path (default: my_live_chat.json, "
        "or my_comments.json with --comment)",
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        metavar="PATH",
        help="Write messages to a SQLite database instead of JSON "
        "(can be inspected with `chatcap db`).",
    )
    parser.add_argument(
        "--append",
        "-a",
        dest="append",
        action="store_true",
        help="Append to an existing output file instead of overwriting. "
        "For JSON captures this also resumes from the saved continuation state "
        "(if present). SQLite captures (--db) always append and resume automatically.",
    )
    parser.add_argument(
        "--keyword",
        dest="keywords",
        action="append",
        default=None,
        help="Keyword filter (repeatable). Case-insensitive substring match on comment.",
    )
    parser.add_argument(
        "--user",
        dest="users",
        action="append",
        default=None,
        help="User filter (repeatable). Case-insensitive substring match on user name or id.",
    )
    parser.add_argument(
        "--workers",
        "-w",
        dest="workers",
        type=int,
        default=0,
        help="Max parallel workers (default: auto based on CPU count).",
    )
    args = parser.parse_args()

    if args.db_path and args.output:
        parser.error("--db and -o/--output are mutually exclusive.")
    if args.comment and args.mode != "auto" and args.mode != "comments":
        parser.error(f"--comment conflicts with --mode {args.mode}.")
    if args.comment:
        args.mode = "comments"

    # Collect URLs from both positional args and batch file
    urls = list(args.video_urls)
    if args.batch_file:
        urls.extend(_read_batch_file(args.batch_file))

    if not urls:
        parser.error(
            "No URLs provided. Provide URL(s) as arguments or use --batch FILE."
        )

    # Deduplicate by video ID
    urls = _deduplicate_urls(urls)

    if len(urls) == 1:
        # Single URL: use existing ChatcapApp
        ChatcapApp(
            video_url=urls[0],
            output_file=args.output,
            comment_mode=args.comment,
            keywords=args.keywords,
            users=args.users,
            append=args.append,
            db_path=args.db_path,
            mode=args.mode,
            auto_fallback=args.auto_fallback,
        ).run()
    else:
        # Multiple URLs: use batch processor
        from .batch import BatchProcessor

        processor = BatchProcessor(
            urls=urls,
            output_file=args.output,
            comment_mode=args.comment,
            keywords=args.keywords,
            users=args.users,
            append=args.append,
            max_workers=args.workers,
            db_path=args.db_path,
            mode=args.mode,
            auto_fallback=args.auto_fallback,
        )
        processor.run()
