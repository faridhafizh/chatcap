"""CLI entry point for ``chatcap analyze`` / ``python -m chatcap.analytics``."""

from __future__ import annotations

import argparse
import json
import sys

from .core import analyze_file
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
    parser.add_argument("file", help="Path to saved chat JSON (e.g. my_live_chat.json)")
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

    try:
        a = analyze_file(args.file, top=args.top, bucket_spec=args.bucket)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: cannot analyze {args.file}: {e}", file=sys.stderr)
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
