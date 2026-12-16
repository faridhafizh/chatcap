"""Defensive loading of chatcap JSON output files."""

from __future__ import annotations

import json
from pathlib import Path

from .models import LoadResult


def _summarize(entries: list) -> LoadResult:
    """Build a LoadResult, skipping malformed (non-dict) entries."""
    result = LoadResult(total_in_file=len(entries))
    for entry in entries:
        if not isinstance(entry, dict):
            result.skipped += 1
            continue
        result.messages.append(entry)
        if "like_count" in entry:
            result.has_likes = True
        if (entry.get("message_type") or "").lower() == "comment":
            result.is_comment_mode = True

    # If every row lacks like_count the flag stays False; a single row with
    # like_count=0 still counts as "has likes" (comments always carry it).
    if result.is_comment_mode:
        result.has_likes = True
    return result


def load_messages(path: str | Path) -> LoadResult:
    """Load a chatcap JSON file defensively.

    Skips malformed entries (non-dicts) and counts them. Never raises on bad
    rows; raises only if the file itself is unreadable / not JSON / not a list.
    """
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError(
            f"{path}: expected a JSON array of messages, got {type(data).__name__}"
        )
    return _summarize(data)


def load_messages_from_db(path: str | Path, video_id: str | None = None) -> LoadResult:
    """Load messages from a SQLite database created with ``--db``."""
    from ..db import ChatDatabase

    with ChatDatabase(path, create=False) as db:
        messages = db.load_messages(video_id)
    return _summarize(messages)
