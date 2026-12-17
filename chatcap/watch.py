"""Watch a channel/live URL and auto-start capture when a stream goes live."""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass

from .downloader import _Downloader


@dataclass
class LiveStatus:
    video_id: str | None
    is_live: bool
    title: str = ""
    source_url: str = ""


def _extract_video_id_from_html(html: str) -> str | None:
    patterns = [
        r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"',
        r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})"',
        r'<meta property="og:url" content="https://www\.youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})"',
    ]
    for pattern in patterns:
        m = re.search(pattern, html)
        if m:
            return m.group(1)
    return None


def _extract_title(html: str) -> str:
    m = re.search(r'<meta name="title" content="([^"]*)">', html)
    if m:
        return m.group(1)
    m = re.search(r'"title"\s*:\s*"([^"]{1,120})"', html)
    return m.group(1) if m else ""


def resolve_live_status(
    url: str, *, downloader: _Downloader | None = None
) -> LiveStatus:
    """Resolve a URL to a live video ID when possible.

    Accepts video URLs, /live URLs, channel URLs, and @handle URLs.
    """
    dl = downloader or _Downloader()
    source_url = url

    # If it's already a concrete watch URL/video id, just inspect it.
    vid = dl.extract_video_id(url)
    looks_like_video = (
        "watch?" in url
        or "youtu.be/" in url
        or "/embed/" in url
        or "/v/" in url
        or "/shorts/" in url
        or "/live/" in url
        or (len(vid) == 11 and url.strip() == vid)
    )

    if looks_like_video:
        page_url = f"https://www.youtube.com/watch?v={vid}"
        html = dl.fetch_html(page_url)
        is_live = bool(re.search(r'"isLive"\s*:\s*true', html)) or bool(
            re.search(r'"isLiveNow"\s*:\s*true', html)
        )
        return LiveStatus(
            video_id=vid,
            is_live=is_live,
            title=_extract_title(html),
            source_url=page_url,
        )

    # Channel/handle/live URL: fetch and look for a live watch page/video id.
    html = dl.fetch_html(url)
    found_vid = _extract_video_id_from_html(html) or None
    is_live = bool(re.search(r'"isLive"\s*:\s*true', html)) or bool(
        re.search(r'"isLiveNow"\s*:\s*true', html)
    )

    # Some channel pages expose a videoId but not a clear live flag in the same
    # place; verify by fetching the watch page when we found a candidate.
    if found_vid and not is_live:
        watch_html = dl.fetch_html(f"https://www.youtube.com/watch?v={found_vid}")
        is_live = bool(re.search(r'"isLive"\s*:\s*true', watch_html)) or bool(
            re.search(r'"isLiveNow"\s*:\s*true', watch_html)
        )
        html = watch_html
    elif found_vid and is_live:
        # Best effort: title from current page is fine.
        pass

    if not found_vid:
        return LiveStatus(
            video_id=None,
            is_live=False,
            title=_extract_title(html),
            source_url=source_url,
        )

    return LiveStatus(
        video_id=found_vid,
        is_live=is_live,
        title=_extract_title(html),
        source_url=f"https://www.youtube.com/watch?v={found_vid}",
    )


def watch_main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="chatcap watch",
        description="Watch a YouTube channel/live URL and auto-start capture when live.",
    )
    parser.add_argument(
        "url", help="Channel URL, @handle/live URL, or video URL to watch"
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=60,
        help="Polling interval in seconds (default: 60)",
    )
    parser.add_argument(
        "--once", action="store_true", help="Exit after the first live capture ends"
    )
    parser.add_argument(
        "--comment",
        "--comments",
        dest="comment",
        action="store_true",
        help="Capture comments instead of live chat",
    )
    parser.add_argument(
        "--mode",
        dest="mode",
        choices=("auto", "live", "comments"),
        default="auto",
        help="Capture mode once live (default: auto).",
    )
    parser.add_argument(
        "--no-fallback",
        dest="auto_fallback",
        action="store_false",
        help="Do not fall back to the other mode when the chosen one is unavailable",
    )
    parser.add_argument(
        "-o", "--output", default=None, help="Output JSON path (or omit with --db)"
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        metavar="PATH",
        help="SQLite database for captured messages",
    )
    parser.add_argument(
        "--append", "-a", action="store_true", help="Append/resume JSON output"
    )
    parser.add_argument(
        "--keyword",
        dest="keywords",
        action="append",
        default=None,
        help="Keyword filter (repeatable)",
    )
    parser.add_argument(
        "--user",
        dest="users",
        action="append",
        default=None,
        help="User filter (repeatable)",
    )
    args = parser.parse_args(argv)

    if args.interval < 5:
        parser.error("--interval must be >= 5 seconds")
    if args.db_path and args.output:
        parser.error("--db and -o/--output are mutually exclusive.")

    from .app import ChatcapApp

    dl = _Downloader()
    seen_live: set[str] = set()
    print(f"Watching: {args.url}")
    print(f"Polling every {args.interval}s. Press Ctrl+C to stop.")

    try:
        while True:
            try:
                status = resolve_live_status(args.url, downloader=dl)
            except Exception as e:  # noqa: BLE001 - watcher should keep trying
                print(f"[watch] check failed: {e}", file=sys.stderr)
                time.sleep(args.interval)
                continue

            if status.is_live and status.video_id:
                if status.video_id in seen_live and not args.once:
                    print(
                        f"[watch] live video {status.video_id} already handled; waiting..."
                    )
                else:
                    title = f" — {status.title}" if status.title else ""
                    print(f"[watch] LIVE: {status.video_id}{title}")
                    print(f"[watch] starting capture: {status.source_url}")
                    seen_live.add(status.video_id)
                    try:
                        ChatcapApp(
                            video_url=status.source_url,
                            output_file=args.output,
                            comment_mode=args.comment,
                            keywords=args.keywords,
                            users=args.users,
                            append=args.append,
                            db_path=args.db_path,
                            mode="comments" if args.comment else args.mode,
                            auto_fallback=args.auto_fallback,
                        ).run()
                    except KeyboardInterrupt:
                        print("\n[watch] stopped.")
                        return 130
                    except Exception as e:  # noqa: BLE001 - keep watcher alive
                        print(f"[watch] capture error: {e}", file=sys.stderr)
                        # Allow retry on next poll if capture failed.
                        seen_live.discard(status.video_id)

                    if args.once:
                        return 0
                    print(
                        f"[watch] capture ended; watching again in {args.interval}s..."
                    )
            else:
                vid = status.video_id or "(no video)"
                print(f"[watch] not live ({vid}); next check in {args.interval}s")

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[watch] stopped.")
        return 130
