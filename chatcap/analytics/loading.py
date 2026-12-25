"""Defensive loading of chatcap JSON output files."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .models import LoadResult

_CHUNK = 1 << 20


def iter_json_array(fh) -> Iterator[Any]:
    """Yield entries of a top-level JSON array from a text file object.

    Streams with ``JSONDecoder.raw_decode`` over a sliding buffer instead of
    reading/decoding the whole file at once, so peak memory stays flat for
    very large captures. Raises ``ValueError`` if the content is not a JSON
    array (including a truncated/unparseable file).
    """
    decoder = json.JSONDecoder()
    buf = ""
    idx = 0
    started = False
    eof = False

    while True:
        # Skip whitespace / element separators between entries.
        while idx < len(buf) and buf[idx] in " \t\r\n,":
            idx += 1
        if idx >= len(buf):
            if eof:
                raise ValueError("expected a JSON array of messages, got end of file")
            chunk = fh.read(_CHUNK)
            if not chunk:
                eof = True
                continue
            buf = buf[idx:] + chunk
            idx = 0
            continue

        ch = buf[idx]
        if not started:
            if ch != "[":
                raise ValueError(f"expected a JSON array of messages, got {ch!r}...")
            started = True
            idx += 1
            continue
        if ch == "]":
            return

        try:
            obj, idx = decoder.raw_decode(buf, idx)
        except json.JSONDecodeError:
            if eof:
                raise
            chunk = fh.read(_CHUNK)
            if not chunk:
                eof = True
                continue
            if idx > _CHUNK:
                buf = buf[idx:]
                idx = 0
            buf += chunk
            continue

        yield obj
        if idx > _CHUNK * 4:
            buf = buf[idx:]
            idx = 0


def iter_message_entries(path: str | Path) -> Iterator[Any]:
    """Yield every entry (dict or not) of a chatcap JSON file, streaming."""
    with Path(path).open(encoding="utf-8") as fh:
        yield from iter_json_array(fh)


def iter_messages(path: str | Path) -> Iterator[dict]:
    """Yield only dict entries of a chatcap JSON file, streaming."""
    for entry in iter_message_entries(path):
        if isinstance(entry, dict):
            yield entry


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
    return _summarize(list(iter_message_entries(path)))


def load_messages_from_db(path: str | Path, video_id: str | None = None) -> LoadResult:
    """Load messages from a SQLite database created with ``--db``."""
    from ..db import ChatDatabase

    with ChatDatabase(path, create=False) as db:
        messages = db.load_messages(video_id)
    return _summarize(messages)


def iter_messages_from_db(
    path: str | Path, video_id: str | None = None
) -> Iterator[dict]:
    """Yield messages from a SQLite database one row at a time."""
    from ..db import ChatDatabase

    db = ChatDatabase(path, create=False)
    try:
        yield from db.iter_messages(video_id)
    finally:
        db.close()
