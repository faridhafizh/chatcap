"""Pure helpers for the Qt GUI (no Qt imports, unit-testable offscreen)."""

from __future__ import annotations

import contextlib
import hashlib
import html
from collections import Counter

from .analytics.text import tokenize_words
from .sentiment import classify_message
from .utils import PLAIN_TYPES

# Rich colour names used by the TUI, mapped to hex for HTML rendering.
_RICH_HEX = {
    "bright_cyan": "#55ffff",
    "bright_magenta": "#ff55ff",
    "bright_green": "#55ff55",
    "bright_yellow": "#ffff55",
    "bright_blue": "#5555ff",
    "bright_red": "#ff5555",
    "cyan": "#00aaaa",
    "magenta": "#aa00aa",
    "green": "#00aa00",
    "yellow": "#aaaa00",
    "blue": "#5555ff",
    "red": "#aa0000",
}


def user_hex_color(name: str) -> str:
    """Deterministic hex colour for a username (matches TUI palette order)."""
    from .utils import PALETTE

    digest = int(hashlib.sha256(str(name).encode("utf-8")).hexdigest(), 16)
    return _RICH_HEX.get(PALETTE[digest % len(PALETTE)], "#e6e6e6")


def message_text(msg: dict) -> str:
    return str(msg.get("comment") or msg.get("message") or "")


def format_message_html(msg: dict) -> str:
    """Render one captured message as a single HTML log line (escaped)."""
    user = str(msg.get("user_display_name") or msg.get("author") or "?")
    text = message_text(msg)
    mtype = (msg.get("message_type") or "text").lower()
    ts = str(msg.get("timestamp") or "")

    parts: list[str] = []
    if ts:
        parts.append(f'<span style="color:#8a8a8a">[{html.escape(ts)}]</span> ')
    if mtype == "comment":
        if msg.get("is_reply"):
            parts.append('<span style="color:#8a8a8a">↳ </span>')
        if msg.get("is_pinned"):
            parts.append("📌 ")
    parts.append(
        f'<span style="color:{user_hex_color(user)};font-weight:bold">'
        f"{html.escape(user)}</span>"
    )
    if msg.get("author_is_uploader"):
        parts.append('<span style="color:#55aaaa"> (creator)</span>')
    parts.append('<span style="color:#8a8a8a">: </span>')

    esc_text = html.escape(text)
    if mtype == "super_chat":
        line = f'<span style="color:#ffd700;font-weight:bold">{esc_text}</span>'
        amount = str(msg.get("purchase_amount") or "")
        if amount:
            line += (
                f' <span style="color:#1a1a1a;background:#b8860b;'
                f'font-weight:bold">&nbsp;{html.escape(amount)}&nbsp;</span>'
            )
    elif mtype == "membership":
        line = f'<span style="color:#55ff7a">{esc_text}</span>'
    else:
        line = f'<span style="color:#e6e6e6">{esc_text}</span>'
    parts.append(line)

    if mtype == "comment" and msg.get("like_count"):
        parts.append(
            f'<span style="color:#8a8a8a"> 👍 {html.escape(str(msg["like_count"]))}</span>'
        )
    if mtype not in PLAIN_TYPES:
        parts.append(
            f'<span style="color:#cccc55;font-style:italic"> '
            f"[{html.escape(mtype)}]</span>"
        )
    return "".join(parts)


def parse_csv_values(text: str) -> list[str]:
    """Split a comma-separated GUI filter field into trimmed values."""
    return [v.strip() for v in (text or "").split(",") if v.strip()]


class SessionStats:
    """Incremental aggregates for the GUI sidebar/charts."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.count = 0
        self.likes = 0
        self.super_chats = 0
        self.memberships = 0
        self.replies = 0
        self.users: set[str] = set()
        self.user_counter: Counter = Counter()
        self.word_counter: Counter = Counter()
        self.sentiment_counts: Counter = Counter()
        self.sentiment_compound_sum = 0.0
        # Minute buckets for the timeline chart: key -> count, insertion ordered.
        self.minute_buckets: Counter = Counter()

    def add(self, msg: dict) -> None:
        self.count += 1
        with contextlib.suppress(TypeError, ValueError):
            self.likes += int(msg.get("like_count") or 0)
        mtype = (msg.get("message_type") or "").lower()
        if mtype == "super_chat":
            self.super_chats += 1
        elif mtype == "membership":
            self.memberships += 1
        if msg.get("is_reply"):
            self.replies += 1
        uid = (
            msg.get("user_id") or msg.get("user_handle") or msg.get("user_display_name")
        )
        if uid:
            self.users.add(str(uid))
        name = str(msg.get("user_display_name") or msg.get("author") or "?")
        self.user_counter[name] += 1

        sent = msg.get("_sentiment")
        if not isinstance(sent, dict):
            sent = classify_message(msg) or None
        if isinstance(sent, dict) and sent.get("label"):
            self.sentiment_counts[sent["label"]] += 1
            with contextlib.suppress(TypeError, ValueError):
                self.sentiment_compound_sum += float(sent.get("compound") or 0.0)

        words, _emojis = tokenize_words(message_text(msg))
        self.word_counter.update(words)

        key = self._bucket_key(msg)
        if key is not None:
            self.minute_buckets[key] += 1

    @staticmethod
    def _bucket_key(msg: dict) -> str | None:
        raw = msg.get("video_offset_ms")
        if raw not in (None, ""):
            try:
                total_min = int(float(str(raw))) // 60_000
            except (TypeError, ValueError):
                pass
            else:
                h, m = divmod(total_min, 60)
                return f"{h}:{m:02d}"
        dt = str(msg.get("datetime") or "")
        if len(dt) >= 16:
            return dt[11:16]  # HH:MM wall-clock fallback
        ts = str(msg.get("timestamp") or "")
        return ts[:5] if ts else None

    def timeline_series(self, limit: int = 60) -> list[tuple[str, int]]:
        """Last ``limit`` (label, count) buckets in insertion order."""
        items = list(self.minute_buckets.items())
        return items[-limit:] if limit else items

    def sentiment_summary(self) -> dict:
        total = sum(self.sentiment_counts.values())
        return {
            "positive": self.sentiment_counts.get("POSITIVE", 0),
            "negative": self.sentiment_counts.get("NEGATIVE", 0),
            "neutral": self.sentiment_counts.get("NEUTRAL", 0),
            "total": total,
            "avg_compound": (
                round(self.sentiment_compound_sum / total, 3) if total else 0.0
            ),
        }
