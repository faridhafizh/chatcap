"""Notable-moment detection for captured chats.

Moments are time windows where chat activity is unusually high or unusually
"interesting" (super chat bursts, hype keywords). The detector is pure Python
and works on the same message dicts used everywhere else in chatcap.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .helpers import _message_text, _offset_ms, _parse_dt

DEFAULT_BUCKET_SECONDS = 30
DEFAULT_Z_THRESHOLD = 1.8
DEFAULT_MIN_MESSAGES = 5

# Common hype/reaction tokens. Kept small and generic on purpose; users can
# extend via keywords=.
DEFAULT_KEYWORDS = {
    "gg",
    "pog",
    "poggers",
    "letsgo",
    "let'sgo",
    "wow",
    "omg",
    "lfg",
    "clutch",
    "insane",
    "crazy",
    "hype",
    "nooo",
    "yes",
    "goat",
    "holy",
    "sheesh",
    "wtf",
    "lol",
    "lmao",
}


def _fmt_hms(total_seconds: int) -> str:
    seconds = max(0, int(total_seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f"{h}:{m:02d}:{s:02d}"


def _youtube_t(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if h:
        return f"{h}h{m}m{s}s"
    if m:
        return f"{m}m{s}s"
    return f"{s}s"


def _norm_keywords(keywords: list[str] | None) -> set[str]:
    source = (
        DEFAULT_KEYWORDS if keywords is None else {k.lower() for k in keywords if k}
    )
    return {k.strip().lower() for k in source if k and k.strip()}


def _keyword_hits(text: str, keywords: set[str]) -> int:
    if not text or not keywords:
        return 0
    tokens = re.findall(r"[a-z0-9']+", text.lower())
    return sum(1 for t in tokens if t in keywords)


@dataclass
class Moment:
    start_offset_ms: int
    end_offset_ms: int
    start_label: str
    end_label: str
    message_count: int
    msgs_per_min: float
    baseline_msgs_per_min: float
    z_score: float
    triggers: list[str] = field(default_factory=list)
    top_messages: list[dict] = field(default_factory=list)
    super_chat_count: int = 0
    keyword_hits: int = 0

    @property
    def start_seconds(self) -> int:
        return self.start_offset_ms // 1000

    def to_dict(self) -> dict:
        return {
            "start_offset_ms": self.start_offset_ms,
            "end_offset_ms": self.end_offset_ms,
            "start_seconds": self.start_seconds,
            "start_label": self.start_label,
            "end_label": self.end_label,
            "youtube_t": _youtube_t(self.start_seconds),
            "message_count": self.message_count,
            "msgs_per_min": self.msgs_per_min,
            "baseline_msgs_per_min": self.baseline_msgs_per_min,
            "z_score": self.z_score,
            "triggers": list(self.triggers),
            "super_chat_count": self.super_chat_count,
            "keyword_hits": self.keyword_hits,
            "top_messages": self.top_messages,
        }


def detect_moments(
    messages: list[dict],
    *,
    bucket_seconds: int = DEFAULT_BUCKET_SECONDS,
    z_threshold: float = DEFAULT_Z_THRESHOLD,
    min_messages: int = DEFAULT_MIN_MESSAGES,
    keywords: list[str] | None = None,
    top_messages: int = 3,
) -> list[dict]:
    """Detect notable moments from message timestamps/offsets.

    Returns moments sorted by intensity (z-score, then message count). Each
    moment includes a ``youtube_t`` value like ``1h23m40s`` that can be used as
    a ``?t=`` URL parameter.
    """
    if bucket_seconds <= 0:
        raise ValueError("bucket_seconds must be > 0")
    if not messages:
        return []

    keyword_set = _norm_keywords(keywords)
    bucket_ms = int(bucket_seconds * 1000)

    # Build per-message anchors. Prefer video offsets; fall back to datetime.
    anchors: list[tuple[int, dict]] = []
    dt_points: list[tuple[float, dict]] = []
    for msg in messages:
        off = _offset_ms(msg)
        if off is not None:
            anchors.append((off, msg))
            continue
        dt = _parse_dt(msg)
        if dt is not None:
            dt_points.append((dt.timestamp(), msg))

    kind = "offset"
    if not anchors and dt_points:
        kind = "datetime"
        base = min(ts for ts, _ in dt_points)
        anchors = [(int((ts - base) * 1000), msg) for ts, msg in dt_points]
    elif not anchors:
        return []

    start_ms = min(off for off, _ in anchors)
    end_ms = max(off for off, _ in anchors)
    # Align to bucket boundary for stable, human-friendly labels.
    anchor_ms = (start_ms // bucket_ms) * bucket_ms
    span_ms = max(end_ms - anchor_ms, 0)
    n_buckets = int(span_ms // bucket_ms) + 1

    buckets: list[list[dict]] = [[] for _ in range(n_buckets)]
    for off, msg in anchors:
        idx = int((off - anchor_ms) // bucket_ms)
        idx = min(max(idx, 0), n_buckets - 1)
        buckets[idx].append(msg)

    counts = [len(b) for b in buckets]
    total = sum(counts)
    if total == 0:
        return []

    mean = total / len(counts)
    variance = sum((c - mean) ** 2 for c in counts) / len(counts)
    std = math.sqrt(variance)
    baseline_per_min = mean * (60.0 / bucket_seconds)

    moments: list[Moment] = []
    for i, bucket in enumerate(buckets):
        count = len(bucket)
        if count <= 0:
            continue

        bucket_start_ms = anchor_ms + i * bucket_ms
        bucket_end_ms = bucket_start_ms + bucket_ms
        z = (count - mean) / std if std > 0 else (1.0 if count > mean else 0.0)
        msgs_per_min = count * (60.0 / bucket_seconds)

        super_chats = sum(
            1
            for m in bucket
            if (m.get("message_type") or "").lower() in {"super_chat", "superchat"}
        )
        hits = sum(_keyword_hits(_message_text(m), keyword_set) for m in bucket)

        triggers: list[str] = []
        is_spike = count >= min_messages and (
            z >= z_threshold or (std == 0 and count > mean)
        )
        if is_spike:
            triggers.append("spike")
        if super_chats >= 2:
            triggers.append("superchat_burst")
        if hits >= 3 and hits >= max(2, count // 3):
            triggers.append("keyword_surge")
        if not triggers:
            continue

        # Pick representative messages: super chats first, then longer messages.
        def _msg_score(m: dict) -> tuple:
            mtype = (m.get("message_type") or "").lower()
            is_paid = 1 if mtype in {"super_chat", "superchat"} else 0
            try:
                likes = int(m.get("like_count") or 0)
            except (TypeError, ValueError):
                likes = 0
            return (is_paid, likes, len(_message_text(m)))

        top = []
        for m in sorted(bucket, key=_msg_score, reverse=True)[:top_messages]:
            top.append(
                {
                    "timestamp": (m.get("timestamp") or "").strip()
                    or _fmt_hms(bucket_start_ms // 1000),
                    "user": (
                        m.get("user_display_name") or m.get("author") or "Unknown"
                    ),
                    "message_type": (m.get("message_type") or "text").lower(),
                    "text": _message_text(m)[:160],
                }
            )

        start_label = _fmt_hms(bucket_start_ms // 1000)
        end_label = _fmt_hms(bucket_end_ms // 1000)
        if kind == "datetime":
            # Keep labels relative but explicit when derived from datetime anchors.
            start_label = f"+{start_label}"
            end_label = f"+{end_label}"

        moments.append(
            Moment(
                start_offset_ms=bucket_start_ms,
                end_offset_ms=bucket_end_ms,
                start_label=start_label,
                end_label=end_label,
                message_count=count,
                msgs_per_min=round(msgs_per_min, 2),
                baseline_msgs_per_min=round(baseline_per_min, 2),
                z_score=round(z, 2),
                triggers=triggers,
                top_messages=top,
                super_chat_count=super_chats,
                keyword_hits=hits,
            )
        )

    moments.sort(key=lambda m: (-m.z_score, -m.message_count, m.start_offset_ms))
    return [m.to_dict() for m in moments]
