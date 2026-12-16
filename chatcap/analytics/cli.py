"""CLI entry point for ``chatcap analyze`` / ``python -m chatcap.analytics``."""

from __future__ import annotations

import argparse
import json
import sys

from .core import analyze_file, analyze_messages
from .loading import load_messages_from_db
from .rendering import print_tables, write_json, write_markdown


def analyze_main(argv: list[str] | None = None) -> int:
    """Entry point for ``chatcap analyze`` / ``python -m chatcap.analytics``."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="chatcap analyze",
        description="Analyze a saved chatcap JSON file (most active users, "
        "word frequency, most liked, timeline, peak activity, "
        "participation ranking).",
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Path to saved chat JSON (e.g. my_live_chat.json)",
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        metavar="PATH",
        help="Analyze a SQLite database created with `chatcap ... --db`",
    )
    parser.add_argument(
        "--video-id",
        default=None,
        help="Only analyze this video ID (useful with --db)",
    )
    parser.add_argument(
        "--top", type=int, default=10, help="Top-N for ranked lists (default: 10)"
    )
    parser.add_argument(
        "--bucket",
        default=None,
        help="Timeline bucket size: 60s, 5m, 1h, 1d "
        "(default: auto — per-minute <2h, 5-min 2–8h, hourly >8h)",
    )
    parser.add_argument(
        "--moment-bucket",
        default="30s",
        help="Notable-moment window size (default: 30s). Examples: 30s, 1m, 2m",
    )
    parser.add_argument(
        "--moment-keyword",
        action="append",
        default=None,
        help="Keyword to treat as hype for moment detection (repeatable). "
        "Defaults to a built-in list (gg, pog, clutch, omg, ...).",
    )
    parser.add_argument(
        "-o",
        "--json",
        dest="json_out",
        default=None,
        help="Also write machine-readable JSON to this path",
    )
    parser.add_argument(
        "--markdown",
        dest="md_out",
        default=None,
        help="Also write a Markdown report with ASCII charts to this path",
    )
    parser.add_argument(
        "--no-tables",
        action="store_true",
        help="Suppress terminal tables (useful when writing files)",
    )
    args = parser.parse_args(argv)

    if args.db_path and args.file:
        parser.error("provide either a JSON file or --db, not both.")
    if not args.db_path and not args.file:
        parser.error("provide a JSON file or --db PATH.")
    if args.video_id and not args.db_path:
        parser.error("--video-id requires --db.")

    try:
        from .helpers import _parse_bucket

        moments_bucket_seconds = _parse_bucket(args.moment_bucket)
        if args.db_path:
            res = load_messages_from_db(args.db_path, args.video_id)
            a = analyze_messages(
                res.messages,
                top=args.top,
                bucket_spec=args.bucket,
                skipped=res.skipped,
                total_in_file=res.total_in_file,
                file_path=args.db_path,
                has_likes=res.has_likes,
                moments_bucket_seconds=moments_bucket_seconds,
                moments_keywords=args.moment_keyword,
            )
        else:
            a = analyze_file(
                args.file,
                top=args.top,
                bucket_spec=args.bucket,
                moments_bucket_seconds=moments_bucket_seconds,
                moments_keywords=args.moment_keyword,
            )
    except (OSError, ValueError, json.JSONDecodeError) as e:
        source = args.db_path or args.file
        print(f"error: cannot analyze {source}: {e}", file=sys.stderr)
        return 2

    if args.json_out:
        try:
            write_json(a, args.json_out)
        except OSError as e:
            print(f"error: cannot write JSON {args.json_out}: {e}", file=sys.stderr)
            return 2
    if args.md_out:
        try:
            write_markdown(a, args.md_out)
        except OSError as e:
            print(f"error: cannot write Markdown {args.md_out}: {e}", file=sys.stderr)
            return 2

    if not args.no_tables:
        print_tables(a, top=args.top)
    return 0
