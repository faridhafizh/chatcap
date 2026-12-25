"""``chatcap db`` subcommands: list, export and query SQLite captures."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .db import ChatDatabase
from .storage import save_json_atomic


def _fmt_offset(ms: int | None) -> str:
    if ms is None:
        return "—"
    seconds = int(ms) // 1000
    sign = "-" if seconds < 0 else ""
    seconds = abs(seconds)
    return f"{sign}{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _cmd_list(args: argparse.Namespace) -> int:
    with ChatDatabase(args.path, create=False) as db:
        summaries = db.video_summaries()

    if not summaries:
        print(f"No messages in {args.path}", file=sys.stderr)
        return 0

    headers = ["Video ID", "Messages", "Users", "Range"]
    rows = []
    for s in summaries:
        if s["first_datetime"]:
            first, last = s["first_datetime"], s["last_datetime"]
            span = f"{first} → {last}"
        else:
            span = (
                f"{_fmt_offset(s['first_offset_ms'])} → "
                f"{_fmt_offset(s['last_offset_ms'])}"
            )
        rows.append(
            [s["video_id"] or "(unknown)", str(s["messages"]), str(s["users"]), span]
        )

    try:
        from rich.console import Console
        from rich.table import Table

        table = Table(title=f"Captures in {args.path}", show_header=True)
        for h in headers:
            table.add_column(h)
        for row in rows:
            table.add_row(*row)
        Console().print(table)
    except Exception:  # noqa: BLE001 — Rich is optional at runtime
        widths = [
            max(len(headers[i]), max(len(r[i]) for r in rows))
            for i in range(len(headers))
        ]
        for row in [headers, *rows]:
            print("  " + " | ".join(c.ljust(widths[i]) for i, c in enumerate(row)))
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    if args.output:
        output = args.output
    else:
        stem = Path(args.path).with_suffix("")
        suffix = f"-{args.video_id}" if args.video_id else "-export"
        output = str(stem) + suffix + ".json"

    # Stream rows from SQLite (optionally anonymized) into the JSON writer,
    # counting as we go, instead of materializing the whole capture.
    count = 0

    def _counted(source):
        nonlocal count
        for msg in source:
            count += 1
            yield msg

    with ChatDatabase(args.path, create=False) as db:
        messages = db.iter_messages(args.video_id)
        if args.anonymize:
            from .exporters import iter_anonymized

            messages = iter_anonymized(messages)
        save_json_atomic(_counted(messages), output)
    print(f"Wrote {count} messages → {output}")
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if not path.exists():
        print(f"error: database not found: {path}", file=sys.stderr)
        return 2
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as e:
        print(f"error: cannot open {path}: {e}", file=sys.stderr)
        return 2

    try:
        cur = conn.execute(args.sql)
        if cur.description is None:
            print("Query returned no columns.")
            return 0
        headers = [d[0] for d in cur.description]
        rows = cur.fetchall()
    except sqlite3.Error as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()

    if not rows:
        print("(no rows)")
        return 0

    try:
        from rich.console import Console
        from rich.table import Table

        table = Table(show_header=True)
        for h in headers:
            table.add_column(str(h))
        for row in rows:
            table.add_row(
                *[
                    json.dumps(c, ensure_ascii=False) if not isinstance(c, str) else c
                    for c in row
                ]
            )
        Console().print(table)
    except Exception:  # noqa: BLE001 — Rich is optional at runtime
        print(" | ".join(str(h) for h in headers))
        for row in rows:
            print(" | ".join("" if c is None else str(c) for c in row))
    return 0


def db_main(argv: list[str] | None = None) -> int:
    """Entry point for ``chatcap db``."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="chatcap db",
        description="Inspect and export SQLite capture databases.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List captured videos and message counts")
    p_list.add_argument("path", help="SQLite database created with --db")
    p_list.set_defaults(func=_cmd_list)

    p_export = sub.add_parser("export", help="Export messages to a JSON array")
    p_export.add_argument("path", help="SQLite database created with --db")
    p_export.add_argument("-o", "--output", help="Output JSON path")
    p_export.add_argument("--video-id", help="Only export this video ID")
    p_export.add_argument(
        "--anonymize", action="store_true", help="Replace identities with pseudonyms"
    )
    p_export.set_defaults(func=_cmd_export)

    p_query = sub.add_parser("query", help="Run a read-only SQL query")
    p_query.add_argument("path", help="SQLite database created with --db")
    p_query.add_argument("sql", help="SQL query (read-only)")
    p_query.set_defaults(func=_cmd_query)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, sqlite3.Error, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
