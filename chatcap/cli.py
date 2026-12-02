"""Command-line entry point for Chatcap.

Run with ``python -m chatcap URL`` or ``python index.py URL``.
Install dependencies with ``pip install -e .``.

Subcommand:
    chatcap analyze <saved.json> [--top N] [--bucket 5m]
                                     [--json out.json] [--markdown report.md]
        Offline analytics over a saved chat JSON file (no capture).
"""

import argparse
import sys



def main() -> None:
    # ``chatcap analyze <file>`` — offline analytics, no capture needed.
    if len(sys.argv) > 1 and sys.argv[1] == "analyze":
        from .analytics import analyze_main
        raise SystemExit(analyze_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "export":
        export_parser = argparse.ArgumentParser(description="Export a saved Chatcap JSON array.")
        export_parser.add_argument("file")
        export_parser.add_argument("--format", choices=("json", "csv", "md", "html"), required=True)
        export_parser.add_argument("-o", "--output")
        export_parser.add_argument("--anonymize", action="store_true")
        export_args = export_parser.parse_args(sys.argv[2:])
        import json
        from pathlib import Path
        from .exporters import anonymize_messages, export_messages
        messages = json.loads(Path(export_args.file).read_text(encoding="utf-8"))
        if not isinstance(messages, list): export_parser.error("input must be a JSON array")
        if export_args.anonymize: messages = anonymize_messages(messages)
        output = export_args.output or str(Path(export_args.file).with_suffix(f".{export_args.format}"))
        export_messages(messages, output, export_args.format)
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
        "video_url",
        help="YouTube video URL (e.g. https://www.youtube.com/watch?v=VIDEO_ID)",
    )
    parser.add_argument(
        "--comment", "--comments",
        dest="comment",
        action="store_true",
        help="Scrape ALL regular comments (including replies) of the video or of an "
             "ended live stream, instead of streaming the live chat.",
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="Output JSON file path (default: my_live_chat.json, "
        "or my_comments.json with --comment)",
    )
    parser.add_argument(
        "--append", "-a",
        dest="append",
        action="store_true",
        help="Append to an existing output file instead of overwriting.",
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
    args = parser.parse_args()

    ChatcapApp(
        video_url=args.video_url,
        output_file=args.output,
        comment_mode=args.comment,
        keywords=args.keywords,
        users=args.users,
        append=args.append,
    ).run()
