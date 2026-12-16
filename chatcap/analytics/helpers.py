"""Shared helpers for message fields, time parsing and buckets."""

from __future__ import annotations

import re
from datetime import datetime

from .constants import _BUCKET_MAP


def _user_key(msg: dict) -> tuple[str, str, str]:
    """Return (display_name, handle, user_id) with sensible fallbacks."""
    name = (
        msg.get("user_display_name") or msg.get("author") or "Unknown"
    ).strip() or "Unknown"
    handle = (msg.get("user_handle") or "").strip()
    uid = (msg.get("user_id") or "").strip()
    if not handle and name:
        handle = name if name.startswith("@") else f"@{name.replace(' ', '')}"
    return name, handle, uid


def _message_text(msg: dict) -> str:
    return (msg.get("comment") or msg.get("message") or "").strip()


def _parse_dt(msg: dict) -> datetime | None:
    """Parse datetime (ISO). Returns None on failure."""
    raw = (msg.get("datetime") or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _offset_ms(msg: dict) -> int | None:
    """Parse video_offset_ms. Returns None on failure or negative."""
    raw = msg.get("video_offset_ms")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        ms = int(float(str(raw)))
        return ms if ms >= 0 else None
    except (TypeError, ValueError):
        return None


def _timestamp_label(msg: dict) -> str:
    """Best human label for a message moment (stream time or date)."""
    ts = (msg.get("timestamp") or "").strip()
    if ts:
        return ts
    dt = _parse_dt(msg)
    if dt:
        return dt.isoformat(timespec="seconds")
    return "unknown"


def _parse_bucket(spec: str) -> int:
    """Parse '5m' / '60s' / '1h' / '90' (seconds) into seconds."""
    spec = spec.strip().lower()
    if not spec:
        raise ValueError("empty bucket spec")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z]+)?", spec)
    if not m:
        raise ValueError(f"bad bucket spec: {spec!r} (examples: 60s, 5m, 1h, 1d)")
    num, unit = m.groups()
    if unit is None:
        return int(num)
    if unit not in _BUCKET_MAP:
        raise ValueError(f"bad bucket unit: {unit!r} (use s/m/h/d)")
    return int(float(num) * _BUCKET_MAP[unit])


def _choose_auto_bucket(duration_seconds: float) -> int:
    """Auto granularity: <2h per-minute, 2-8h 5-min, >8h per-hour."""
    if duration_seconds < 2 * 3600:
        return 60
    if duration_seconds < 8 * 3600:
        return 300
    return 3600
