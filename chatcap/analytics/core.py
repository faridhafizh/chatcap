"""Core single-pass metric engine."""

from __future__ import annotations

import bisect
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

from .helpers import (
    _choose_auto_bucket,
    _message_text,
    _offset_ms,
    _parse_bucket,
    _parse_dt,
    _timestamp_label,
    _user_key,
)
from .loading import iter_message_entries, iter_messages_from_db
from .models import Analysis, UserStats
from .moments import (
    DEFAULT_BUCKET_SECONDS,
    _norm_keywords,
    detect_moments_from_anchors,
    message_anchor,
)
from .text import tokenize_words


def analyze_messages(
    messages: Iterable[dict],
    *,
    top: int = 10,
    bucket_spec: str | None = None,
    skipped: int = 0,
    total_in_file: int | None = None,
    file_path: str = "",
    has_likes: bool | None = False,
    moments_bucket_seconds: int = DEFAULT_BUCKET_SECONDS,
    moments_keywords: list[str] | None = None,
) -> Analysis:
    """Run all metrics over ``messages`` in a single streaming pass.

    ``messages`` may be a list or any one-shot iterable (e.g. the streaming
    loaders): word/emoji counts, most-liked, timeline anchors and moment
    data are all accumulated during the one iteration, so callers never need
    to materialize the whole capture. Non-dict entries are counted as
    skipped. ``has_likes=None`` auto-detects like data during the pass
    (presence of a ``like_count`` key, or comment mode).
    """
    a = Analysis(skipped=skipped, total_in_file=total_in_file or 0, file_path=file_path)

    n = 0
    seq = 0
    saw_like_key = False
    saw_comment = False
    type_counter: Counter = Counter()
    word_counter: Counter = Counter()
    emoji_counter: Counter = Counter()
    user_map: dict[tuple[str, str], UserStats] = {}

    # Bounded most-liked selection (sorted keys mirror the old final sort:
    # likes desc, user asc, original order for ties).
    liked_keys: list[tuple] = []
    liked_vals: list[dict] = []
    liked_total = 0

    # Compact moment rows for the post-pass bucketing.
    keyword_set = _norm_keywords(moments_keywords)
    moment_rows: list[tuple] = []

    # Per-message anchors for timeline fallback
    offsets: list[int] = []
    dts: list[datetime] = []
    dated_flags: list[bool] = []

    for msg in messages:
        if not isinstance(msg, dict):
            skipped += 1
            a.skipped = skipped
            continue
        seq += 1
        if "like_count" in msg:
            saw_like_key = True
        mtype = (msg.get("message_type") or "text").lower()
        if mtype == "comment":
            saw_comment = True
        type_counter[mtype] += 1
        n += 1

        name, handle, uid = _user_key(msg)
        key = (uid or handle or name, name)  # uid is most stable
        stats = user_map.get(key)
        if stats is None:
            stats = UserStats(name=name, handle=handle, user_id=uid)
            user_map[key] = stats
        stats.messages += 1
        stats.types[mtype] += 1
        try:
            like_count = int(msg.get("like_count") or 0)
        except (TypeError, ValueError):
            like_count = 0
        stats.likes_received += like_count

        text = _message_text(msg)
        stats.chars += len(text)

        words, emojis = tokenize_words(text)
        word_counter.update(words)
        emoji_counter.update(emojis)

        dt = _parse_dt(msg)
        off = _offset_ms(msg)
        dated = dt is not None
        dated_flags.append(dated)
        if dt is not None:
            dts.append(dt)
            if stats.first_seen is None or dt < stats.first_seen:
                stats.first_seen = dt
                stats.first_label = _timestamp_label(msg)
            if stats.last_seen is None or dt > stats.last_seen:
                stats.last_seen = dt
                stats.last_label = _timestamp_label(msg)
        if off is not None:
            offsets.append(off)

        # Most-liked candidates (bounded to top-N during the pass).
        if like_count > 0:
            liked_total += 1
            if top > 0:
                cand_key = (-like_count, name.lower(), seq)
                pos = bisect.bisect_right(liked_keys, cand_key)
                liked_keys.insert(pos, cand_key)
                liked_vals.insert(
                    pos,
                    {
                        "like_count": like_count,
                        "user": name,
                        "handle": handle,
                        "timestamp": _timestamp_label(msg),
                        "text": text[:120],
                        "message_type": mtype,
                    },
                )
                if len(liked_vals) > top:
                    liked_keys.pop()
                    liked_vals.pop()

        moment_rows.append(message_anchor(msg, keyword_set, off, dt, text))

    if total_in_file is None:
        total_in_file = n + skipped
        a.total_in_file = total_in_file
    eff_has_likes = (saw_like_key or saw_comment) if has_likes is None else has_likes

    # ---- summary -------------------------------------------------------
    date_range = ""
    duration_seconds = None
    if dts:
        dmin, dmax = min(dts), max(dts)
        duration_seconds = (dmax - dmin).total_seconds()
        date_range = f"{dmin.isoformat(timespec='seconds')} → {dmax.isoformat(timespec='seconds')}"
    elif offsets:
        duration_seconds = max(offsets) / 1000.0 if offsets else 0
        date_range = "n/a (offset only)"
    avg_per_min = None
    if duration_seconds and duration_seconds > 0:
        avg_per_min = round(n / (duration_seconds / 60), 2)

    a.summary = {
        "total_messages": n,
        "total_in_file": total_in_file,
        "skipped_malformed": skipped,
        "unique_users": len(user_map),
        "message_types": dict(type_counter),
        "date_range": date_range,
        "duration_seconds": (
            round(duration_seconds, 1) if duration_seconds is not None else None
        ),
        "avg_messages_per_minute": avg_per_min,
        "has_likes": eff_has_likes,
    }

    # ---- 1. Most Active Users ------------------------------------------
    users_sorted = sorted(
        user_map.values(), key=lambda u: (-u.messages, u.name.lower())
    )
    a.most_active_users = [
        {
            "rank": i + 1,
            "user": u.name,
            "handle": u.handle,
            "user_id": u.user_id,
            "messages": u.messages,
            "share_pct": round(100 * u.messages / n, 2) if n else 0.0,
            "message_types": dict(u.types),
        }
        for i, u in enumerate(users_sorted[:top])
    ]

    # ---- 2. Most Repeated Words (+ emojis separately) -------------------
    a.most_repeated_words = [
        {"rank": i + 1, "word": w, "count": c}
        for i, (w, c) in enumerate(word_counter.most_common(top))
    ]
    a.most_repeated_emojis = [
        {"rank": i + 1, "emoji": e, "count": c}
        for i, (e, c) in enumerate(emoji_counter.most_common(top))
    ]

    # ---- 3. Most Liked Comments (collected during the single pass) -------
    a.most_liked_available = eff_has_likes
    if eff_has_likes:
        a.most_liked = liked_vals
        if liked_total == 0:
            a.most_liked_note = "Has like_count field but no positive likes found."
        elif liked_total <= top:
            a.most_liked_note = ""
        else:
            a.most_liked_note = f"Top {top} of {liked_total} liked messages."
    else:
        a.most_liked = []
        a.most_liked_note = (
            "No like_count data in this file (live chat messages don't carry likes; "
            "use a --comment file for this metric)."
        )

    # ---- 4. Message Frequency Timeline + 5. Peak Activity ----------------
    bucket_seconds = None
    timeline: list[dict] = []
    timeline_kind = "none"
    timeline_note = ""

    if bucket_spec is not None:
        try:
            bucket_seconds = _parse_bucket(bucket_spec)
        except ValueError as e:
            timeline_note = (
                f"Invalid --bucket spec ({e}); auto granularity used instead."
            )
            bucket_seconds = None

    if dts:
        anchor = min(dts)
        if bucket_seconds is None:
            dur = (max(dts) - min(dts)).total_seconds()
            bucket_seconds = _choose_auto_bucket(dur)
        # Bucket relative to anchor; include empty buckets as zeros.
        span = (max(dts) - min(dts)).total_seconds()
        n_buckets = int(span // bucket_seconds) + 1 if span > 0 else 1
        counts = Counter()
        for dt in dts:
            idx = int((dt - anchor).total_seconds() // bucket_seconds)
            counts[idx] += 1
        # Label: first message in bucket — use datetime iso for that bucket.
        timeline_kind = "datetime"
        for i in range(n_buckets):
            start_dt = anchor + timedelta(seconds=i * bucket_seconds)
            timeline.append(
                {
                    "bucket": i,
                    "start": start_dt.isoformat(timespec="seconds"),
                    "count": counts.get(i, 0),
                }
            )
        if not dated_flags or all(dated_flags):
            timeline_note = timeline_note or (
                f"Bucketed by datetime into {bucket_seconds}s intervals "
                f"(auto: per-minute <2h, 5-min 2–8h, hourly >8h; override with --bucket)."
            )
        else:
            timeline_note = timeline_note or (
                f"Partial datetimes ({sum(dated_flags)}/{len(dated_flags)} parsed); "
                "buckets cover dated messages only."
            )
    elif offsets:
        # No datetimes but stream offsets (replay/live without datetime).
        anchor_ms = min(offsets)
        if bucket_seconds is None:
            dur_s = (max(offsets) - anchor_ms) / 1000.0
            bucket_seconds = _choose_auto_bucket(dur_s)
        bucket_ms = int(bucket_seconds * 1000)
        counts = Counter()
        for off in offsets:
            idx = (off - anchor_ms) // bucket_ms
            counts[idx] += 1
        n_buckets = (max(offsets) - anchor_ms) // bucket_ms + 1 if offsets else 1
        timeline_kind = "offset"
        for i in range(int(n_buckets)):
            timeline.append(
                {
                    "bucket": i,
                    "start": f"offset {anchor_ms + i * bucket_ms}ms",
                    "count": counts.get(i, 0),
                }
            )
        timeline_note = timeline_note or (
            f"No parseable datetimes; bucketed by video_offset_ms into {bucket_seconds}s intervals."
        )
    else:
        timeline_note = (
            timeline_note or "No timeline data (no parseable datetime or offset)."
        )
    if bucket_spec is not None and bucket_seconds is not None and not timeline_note:
        timeline_note = f"Bucketed by {timeline_kind} into {bucket_seconds}s intervals (--bucket {bucket_spec})."

    a.timeline = timeline
    a.summary["timeline_kind"] = timeline_kind
    a.summary["bucket_seconds"] = bucket_seconds
    if timeline_note:
        a.summary["timeline_note"] = timeline_note

    if timeline:
        busy = sorted(timeline, key=lambda b: (-b["count"], b["bucket"]))
        peak = busy[0]
        a.peak_activity = {
            "busiest_bucket": peak["bucket"],
            "busiest_start": peak["start"],
            "busiest_count": peak["count"],
            "top_peaks": [
                {"bucket": b["bucket"], "start": b["start"], "count": b["count"]}
                for b in busy[:3]
            ],
            "bucket_seconds": bucket_seconds,
            "timeline_kind": timeline_kind,
        }
    else:
        a.peak_activity = {"busiest_count": 0, "top_peaks": [], "note": timeline_note}

    # ---- 6. User Participation Ranking (composite) ------------------------
    # Composite = messages (50%) + share% scaled + likes bonus + avg-length bonus.
    # Kept transparent: each component is reported so the ranking is auditable.
    max_msgs = max((u.messages for u in user_map.values()), default=0) or 1
    max_likes = max((u.likes_received for u in user_map.values()), default=0) or 1
    max_avg_len = (
        max(
            ((u.chars / u.messages) if u.messages else 0 for u in user_map.values()),
            default=0,
        )
        or 1
    )

    def _score(u: UserStats) -> float:
        msg_score = 50.0 * (u.messages / max_msgs)
        share_score = (
            0.0  # share is already proportional to messages; keep 10 for scale
        )
        share_score = 10.0 * (u.messages / max_msgs)
        like_score = 25.0 * (u.likes_received / max_likes) if u.likes_received else 0.0
        avg_len = (u.chars / u.messages) if u.messages else 0
        len_score = 15.0 * (avg_len / max_avg_len) if avg_len else 0.0
        return msg_score + share_score + like_score + len_score

    ranked = sorted(
        user_map.values(), key=lambda u: (-_score(u), -u.messages, u.name.lower())
    )
    a.participation_ranking = [
        {
            "rank": i + 1,
            "user": u.name,
            "handle": u.handle,
            "messages": u.messages,
            "share_pct": round(100 * u.messages / n, 2) if n else 0.0,
            "likes_received": u.likes_received,
            "avg_msg_length": round(u.chars / u.messages, 1) if u.messages else 0,
            "first_active": u.first_label,
            "last_active": u.last_label,
            "participation_score": round(_score(u), 2),
        }
        for i, u in enumerate(ranked[:top])
    ]

    # ---- 7. Notable moments (from anchors collected in the pass) ---------
    try:
        if moments_bucket_seconds <= 0:
            raise ValueError("bucket_seconds must be > 0")
        off_rows = [r for r in moment_rows if r[0] is not None]
        if off_rows:
            anchors = [(r[0], r[2], r[3], r[4], r[5]) for r in off_rows]
            kind = "offset"
        else:
            dt_rows = [r for r in moment_rows if r[1] is not None]
            if dt_rows:
                base = min(r[1] for r in dt_rows)
                anchors = [
                    (int((r[1] - base) * 1000), r[2], r[3], r[4], r[5]) for r in dt_rows
                ]
                kind = "datetime"
            else:
                anchors, kind = [], "offset"
        moments = detect_moments_from_anchors(
            anchors,
            kind=kind,
            bucket_seconds=moments_bucket_seconds,
            top_messages=3,
        )
    except ValueError as e:
        moments = []
        a.moments_note = f"Moment detection skipped: {e}"

    a.notable_moments = moments[: max(top, 10)]
    a.summary["notable_moments"] = len(a.notable_moments)
    a.summary["moments_bucket_seconds"] = moments_bucket_seconds
    if not a.notable_moments and not a.moments_note:
        if offsets or dts:
            a.moments_note = "No notable moments detected (chat stayed steady)."
        else:
            a.moments_note = "No moment data (no parseable datetime or offset)."

    return a


def analyze_file(
    path: str | Path,
    *,
    top: int = 10,
    bucket_spec: str | None = None,
    moments_bucket_seconds: int = DEFAULT_BUCKET_SECONDS,
    moments_keywords: list[str] | None = None,
) -> Analysis:
    return analyze_messages(
        iter_message_entries(path),
        top=top,
        bucket_spec=bucket_spec,
        file_path=str(path),
        has_likes=None,
        moments_bucket_seconds=moments_bucket_seconds,
        moments_keywords=moments_keywords,
    )


def analyze_db(
    path: str | Path,
    video_id: str | None = None,
    *,
    top: int = 10,
    bucket_spec: str | None = None,
    moments_bucket_seconds: int = DEFAULT_BUCKET_SECONDS,
    moments_keywords: list[str] | None = None,
) -> Analysis:
    """Analyze a ``--db`` capture, streaming rows from SQLite."""
    return analyze_messages(
        iter_messages_from_db(path, video_id),
        top=top,
        bucket_spec=bucket_spec,
        file_path=str(path),
        has_likes=None,
        moments_bucket_seconds=moments_bucket_seconds,
        moments_keywords=moments_keywords,
    )
