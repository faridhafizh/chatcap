"""Terminal, JSON and Markdown renderers for analysis results."""

from __future__ import annotations

import json
from pathlib import Path

from .constants import _BAR_WIDTH
from .models import Analysis


def _bar(n: int, max_n: int, width: int = _BAR_WIDTH) -> str:
    if max_n <= 0:
        return ""
    filled = int(round(width * n / max_n))
    return "█" * filled + "░" * (width - filled)


def _ascii_table(
    headers: list[str], rows: list[list[str]], widths: list[int] | None = None
) -> str:
    """Fallback plain-text table (used if Rich is unavailable)."""
    if not rows:
        return "  (none)"
    cols = len(headers)
    widths = widths or [
        max(len(headers[i]), max(len(str(r[i])) for r in rows)) for i in range(cols)
    ]

    def fmt(row):
        return "  " + " | ".join(str(c).ljust(widths[i]) for i, c in enumerate(row))

    lines = [fmt(headers), "  " + "-+-".join("-" * w for w in widths)]
    for r in rows:
        lines.append(fmt([str(c) for c in r]))
    return "\n".join(lines)


def print_tables(a: Analysis, top: int = 10) -> None:
    """Print Rich tables (falls back to plain text if Rich missing)."""
    try:
        from rich.console import Console
        from rich.table import Table

        console = Console()
        use_rich = True
    except Exception:
        use_rich = False

    def table(title: str, headers: list[str]) -> Table:
        t = Table(title=title, show_header=True)
        for h in headers:
            t.add_column(h)
        return t

    s = a.summary
    print("=" * 60)
    print(f"CHAT ANALYTICS — {a.file_path or 'messages'}")
    print("=" * 60)
    print(
        f"Messages: {s.get('total_messages')} (skipped {s.get('skipped_malformed')})"
        f" · Users: {s.get('unique_users')}"
        f" · Types: {s.get('message_types')}"
    )
    print(
        f"Range: {s.get('date_range')}"
        f" · Duration: {s.get('duration_seconds')}s"
        f" · Avg/min: {s.get('avg_messages_per_minute')}"
    )
    if s.get("timeline_note"):
        print(f"Timeline: {s['timeline_note']}")
    print()

    max_active = max((r["messages"] for r in a.most_active_users), default=0)
    if use_rich:
        t = table("Most Active Users", ["#", "User", "Msgs", "Share", "Bar"])
        for r in a.most_active_users:
            t.add_row(
                str(r["rank"]),
                f"{r['user']} ({r['handle']})",
                str(r["messages"]),
                f"{r['share_pct']}%",
                _bar(r["messages"], max_active),
            )
        console.print(t)
        print()

        max_w = max((r["count"] for r in a.most_repeated_words), default=0)
        t = table("Most Repeated Words", ["#", "Word", "Count", "Bar"])
        for r in a.most_repeated_words:
            t.add_row(
                str(r["rank"]), r["word"], str(r["count"]), _bar(r["count"], max_w)
            )
        if a.most_repeated_emojis:
            t2 = table("Most Repeated Emojis", ["#", "Emoji", "Count"])
            for r in a.most_repeated_emojis:
                t2.add_row(str(r["rank"]), r["emoji"], str(r["count"]))
            console.print(t2)
            print()
        console.print(t)
        print()

        t = table("Most Liked Comments", ["#", "User", "Likes", "Text"])
        if a.most_liked_available and a.most_liked:
            for i, r in enumerate(a.most_liked, 1):
                t.add_row(str(i), r["user"], str(r["like_count"]), r["text"][:60])
        elif a.most_liked_available:
            t.add_row("-", "-", "-", "(no positive likes)")
        else:
            t.add_row("-", "-", "-", a.most_liked_note)
        console.print(t)
        print()

        t = table(
            f"Message Frequency Timeline ({s.get('bucket_seconds')}s buckets)",
            ["Bucket", "Start", "Count", "Bar"],
        )
        max_t = max((b["count"] for b in a.timeline), default=0)
        for b in a.timeline:
            t.add_row(
                str(b["bucket"]),
                str(b["start"]),
                str(b["count"]),
                _bar(b["count"], max_t),
            )
        console.print(t)
        print()

        if a.peak_activity.get("busiest_count"):
            print(
                f"Peak activity: bucket {a.peak_activity['busiest_bucket']} "
                f"at {a.peak_activity['busiest_start']} — "
                f"{a.peak_activity['busiest_count']} messages"
            )
            print()

        max_sc = max(
            (r["participation_score"] for r in a.participation_ranking), default=0
        )
        t = table(
            "User Participation Ranking",
            ["#", "User", "Msgs", "Share%", "Likes", "AvgLen", "Score", "Bar"],
        )
        for r in a.participation_ranking:
            t.add_row(
                str(r["rank"]),
                r["user"],
                str(r["messages"]),
                str(r["share_pct"]),
                str(r["likes_received"]),
                str(r["avg_msg_length"]),
                str(r["participation_score"]),
                _bar(int(r["participation_score"] * 100), int(max_sc * 100)),
            )
        console.print(t)
    else:
        print(
            _ascii_table(
                ["#", "User", "Msgs", "Share%"],
                [
                    [
                        r["rank"],
                        f"{r['user']} ({r['handle']})",
                        r["messages"],
                        r["share_pct"],
                    ]
                    for r in a.most_active_users
                ],
            )
        )
        print()
        print(
            _ascii_table(
                ["#", "Word", "Count"],
                [[r["rank"], r["word"], r["count"]] for r in a.most_repeated_words],
            )
        )

    print()
    if a.notable_moments:
        print("Notable moments (top spikes / hype windows):")
        rows = []
        for i, m in enumerate(a.notable_moments[:top], start=1):
            top = (m.get("top_messages") or [{}])[0]
            excerpt = f"{top.get('user', '?')}: {top.get('text', '')}"[:60]
            rows.append(
                [
                    i,
                    m.get("start_label", ""),
                    f"?t={m.get('youtube_t', '')}",
                    m.get("message_count", 0),
                    m.get("msgs_per_min", 0),
                    ",".join(m.get("triggers") or []),
                    excerpt,
                ]
            )
        print(
            _ascii_table(
                ["#", "Time", "Jump", "Msgs", "Msgs/min", "Triggers", "Top message"],
                rows,
            )
        )
    else:
        print(f"Notable moments: {a.moments_note or 'none detected'}")


def to_json_dict(a: Analysis) -> dict:
    return {
        "file": a.file_path,
        "summary": a.summary,
        "most_active_users": a.most_active_users,
        "most_repeated_words": a.most_repeated_words,
        "most_repeated_emojis": a.most_repeated_emojis,
        "most_liked": {
            "available": a.most_liked_available,
            "note": a.most_liked_note,
            "items": a.most_liked,
        },
        "timeline": a.timeline,
        "peak_activity": a.peak_activity,
        "participation_ranking": a.participation_ranking,
        "notable_moments": {
            "note": a.moments_note,
            "items": a.notable_moments,
        },
    }


def to_markdown(a: Analysis) -> str:
    L: list[str] = []
    s = a.summary
    L.append(f"# Chat Analytics — `{a.file_path}`")
    L.append("")
    L.append(
        f"- **Total messages:** {s.get('total_messages')} "
        f"(skipped malformed: {s.get('skipped_malformed')})"
    )
    L.append(f"- **Unique users:** {s.get('unique_users')}")
    L.append(f"- **Message types:** {s.get('message_types')}")
    L.append(f"- **Range:** {s.get('date_range')}")
    L.append(f"- **Duration:** {s.get('duration_seconds')}s")
    L.append(f"- **Avg/min:** {s.get('avg_messages_per_minute')}")
    if s.get("timeline_note"):
        L.append(f"- **Timeline:** {s['timeline_note']}")
    L.append("")

    L.append("## Most Active Users")
    L.append("")
    L.append("| # | User | Msgs | Share |")
    L.append("|---|------|------|-------|")
    for r in a.most_active_users:
        L.append(
            f"| {r['rank']} | {r['user']} ({r['handle']}) | {r['messages']} | {r['share_pct']}% |"
        )
    L.append("")

    L.append("## Most Repeated Words")
    L.append("")
    max_w = max((r["count"] for r in a.most_repeated_words), default=0)
    L.append("| # | Word | Count |")
    L.append("|---|------|-------|")
    for r in a.most_repeated_words:
        L.append(f"| {r['rank']} | {r['word']} | {r['count']} |")
    L.append("")
    if a.most_repeated_words:
        L.append("```")
        for r in a.most_repeated_words:
            L.append(f"{r['word']:<20} {r['count']:>5}  {_bar(r['count'], max_w)}")
        L.append("```")
        L.append("")

    if a.most_repeated_emojis:
        L.append("## Most Repeated Emojis")
        L.append("")
        L.append("| # | Emoji | Count |")
        L.append("|---|-------|-------|")
        for r in a.most_repeated_emojis:
            L.append(f"| {r['rank']} | {r['emoji']} | {r['count']} |")
        L.append("")

    L.append("## Most Liked Comments")
    L.append("")
    if a.most_liked_available and a.most_liked:
        if a.most_liked_note:
            L.append(f"_{a.most_liked_note}_")
            L.append("")
        L.append("| # | User | Likes | Text |")
        L.append("|---|------|-------|------|")
        for i, r in enumerate(a.most_liked, 1):
            safe = r["text"].replace("|", "\\|")
            L.append(f"| {i} | {r['user']} | {r['like_count']} | {safe} |")
    else:
        L.append(a.most_liked_note or "No liked messages.")
    L.append("")

    L.append(f"## Message Frequency Timeline ({s.get('bucket_seconds')}s buckets)")
    L.append("")
    L.append("| Bucket | Start | Count |")
    L.append("|--------|-------|-------|")
    for b in a.timeline:
        L.append(f"| {b['bucket']} | {b['start']} | {b['count']} |")
    L.append("")
    if a.timeline:
        max_t = max((b["count"] for b in a.timeline), default=0)
        L.append("```")
        for b in a.timeline:
            L.append(
                f"{b['bucket']:>3} {str(b['start'])[:25]:<25} {b['count']:>5}  {_bar(b['count'], max_t)}"
            )
        L.append("```")
        L.append("")

    L.append("## Peak Chat Activity")
    L.append("")
    if a.peak_activity.get("busiest_count"):
        L.append(
            f"Busiest bucket **#{a.peak_activity['busiest_bucket']}** "
            f"at `{a.peak_activity['busiest_start']}` with "
            f"**{a.peak_activity['busiest_count']}** messages."
        )
        L.append("")
        L.append("| # | Bucket | Start | Count |")
        L.append("|---|--------|-------|-------|")
        for i, p in enumerate(a.peak_activity["top_peaks"], 1):
            L.append(f"| {i} | {p['bucket']} | {p['start']} | {p['count']} |")
    else:
        L.append(a.peak_activity.get("note", "No peak data."))
    L.append("")

    L.append("## User Participation Ranking")
    L.append("")
    L.append("| # | User | Msgs | Share% | Likes | AvgLen | Score |")
    L.append("|---|------|------|--------|-------|--------|-------|")
    for r in a.participation_ranking:
        L.append(
            f"| {r['rank']} | {r['user']} | {r['messages']} | {r['share_pct']} "
            f"| {r['likes_received']} | {r['avg_msg_length']} | {r['participation_score']} |"
        )
    L.append("")

    L.append("## Notable Moments")
    L.append("")
    if a.moments_note:
        L.append(f"> {a.moments_note}")
        L.append("")
    if a.notable_moments:
        L.append("| # | Time | Jump | Msgs/min | z | Triggers | Top message |")
        L.append("| -: | --- | --- | -: | -: | --- | --- |")
        for i, m in enumerate(a.notable_moments, start=1):
            top = m.get("top_messages") or []
            top_text = ""
            if top:
                t = top[0]
                top_text = f"{t.get('user', '?')}: {t.get('text', '')}".replace(
                    "|", "\\|"
                )
            triggers = ", ".join(m.get("triggers") or [])
            L.append(
                f"| {i} | {m.get('start_label', '—')} | `?t={m.get('youtube_t', '')}` | "
                f"{m.get('msgs_per_min', 0)} | {m.get('z_score', 0)} | {triggers} | {top_text} |"
            )
        L.append("")
    else:
        L.append("_No notable moments detected._")
        L.append("")

    return "\n".join(L)


def write_json(a: Analysis, out: str | Path) -> None:
    Path(out).write_text(
        json.dumps(to_json_dict(a), indent=2, ensure_ascii=False), encoding="utf-8"
    )


def write_markdown(a: Analysis, out: str | Path) -> None:
    Path(out).write_text(to_markdown(a), encoding="utf-8")


def format_bar(n: int, max_n: int, width: int = _BAR_WIDTH) -> str:
    """Public wrapper for chart helpers."""
    return _bar(n, max_n, width)
