"""SQLite storage for captured chat messages.

A single-file database that mirrors the JSON schema. Messages are stored as
normalized columns for fast SQL queries, plus the original dict in
``raw_json`` so a round-trip preserves every field (including fields that are
not promoted to their own column).

The writer is safe to share between threads (the app and batch workers both
insert from background threads); a re-entrant lock serialises all access.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .utils import extract_video_id as _extract_video_id

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT,
    video_id TEXT,
    user_id TEXT,
    user_name TEXT,
    user_handle TEXT,
    datetime TEXT,
    video_offset_ms INTEGER,
    timestamp TEXT,
    comment TEXT,
    message_type TEXT,
    badges TEXT,
    purchase_amount TEXT,
    like_count INTEGER,
    is_reply INTEGER,
    parent_id TEXT,
    raw_json TEXT NOT NULL,
    captured_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_message_id
    ON messages(message_id)
    WHERE message_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_messages_video_offset
    ON messages(video_id, video_offset_ms);

CREATE INDEX IF NOT EXISTS idx_messages_user
    ON messages(user_id);

CREATE INDEX IF NOT EXISTS idx_messages_datetime
    ON messages(datetime);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_INSERT_SQL = """
INSERT OR IGNORE INTO messages (
    message_id, video_id, user_id, user_name, user_handle, datetime,
    video_offset_ms, timestamp, comment, message_type, badges,
    purchase_amount, like_count, is_reply, parent_id, raw_json
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def video_id_from_url(url: str) -> str:
    """Extract the YouTube video ID from a URL (or return the input)."""
    return _extract_video_id(url) or url


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _as_bool_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(bool(value))


def _row_from_message(msg: dict, video_id: str | None) -> tuple:
    """Flatten a message dict into the column order of ``_INSERT_SQL``."""
    message_id = msg.get("message_id") or None
    badges = msg.get("badges")
    if isinstance(badges, (list, tuple)):
        badges = json.dumps(list(badges), ensure_ascii=False)

    return (
        message_id,
        video_id,
        msg.get("user_id") or None,
        msg.get("user_display_name") or msg.get("author") or None,
        msg.get("user_handle") or None,
        msg.get("datetime") or None,
        _as_int(msg.get("video_offset_ms")),
        msg.get("timestamp") or None,
        msg.get("comment") or msg.get("message") or "",
        (msg.get("message_type") or "text"),
        _as_text(badges),
        _as_text(msg.get("purchase_amount")),
        _as_int(msg.get("like_count")),
        _as_bool_int(msg.get("is_reply")),
        msg.get("parent_id") or None,
        json.dumps(msg, ensure_ascii=False),
    )


class ChatDatabase:
    """Append-only SQLite sink for chat messages.

    ``insert`` does not commit immediately; call ``flush`` (or ``close``) to
    persist the current batch. The TUI already throttles saves to about once
    per second, so it can simply flush on the same cadence.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        video_id: str | None = None,
        create: bool = True,
    ) -> None:
        self.path = str(path)
        self.video_id = video_id
        self._readonly = not create
        self._closed = False
        self._pending = 0
        self._lock = threading.RLock()

        if not create and not Path(self.path).exists():
            raise FileNotFoundError(f"database not found: {self.path}")

        if create:
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self._conn.commit()
        else:
            self._conn = sqlite3.connect(
                f"file:{self.path}?mode=ro",
                uri=True,
                check_same_thread=False,
            )
            self._conn.execute("PRAGMA busy_timeout=5000")

    # -- writing ---------------------------------------------------------

    def insert(self, msg: dict, video_id: str | None = None) -> bool:
        """Insert one message. Returns False when it was already stored."""
        if self._readonly:
            raise sqlite3.OperationalError("database is read-only")
        row = _row_from_message(msg, video_id or self.video_id)
        with self._lock:
            cur = self._conn.execute(_INSERT_SQL, row)
            self._pending += 1
            return cur.rowcount > 0

    def insert_many(self, messages: list[dict], video_id: str | None = None) -> int:
        """Insert many messages and commit. Returns the number actually added."""
        if self._readonly:
            raise sqlite3.OperationalError("database is read-only")
        vid = video_id or self.video_id
        rows = [_row_from_message(m, vid) for m in messages]
        with self._lock:
            before = self._conn.total_changes
            self._conn.executemany(_INSERT_SQL, rows)
            self._conn.commit()
            self._pending = 0
            return self._conn.total_changes - before

    def flush(self) -> None:
        """Commit pending inserts (no-op for a read-only connection)."""
        if self._readonly:
            return
        with self._lock:
            if self._pending:
                self._conn.commit()
                self._pending = 0

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if not self._readonly:
                with contextlib.suppress(sqlite3.Error):
                    if self._pending:
                        self._conn.commit()
            with contextlib.suppress(sqlite3.Error):
                self._conn.close()
            self._closed = True

    def __enter__(self) -> ChatDatabase:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- reading ---------------------------------------------------------

    def count(self, video_id: str | None = None) -> int:
        with self._lock:
            if video_id:
                cur = self._conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE video_id = ?", (video_id,)
                )
            else:
                cur = self._conn.execute("SELECT COUNT(*) FROM messages")
            return int(cur.fetchone()[0])

    def iter_messages(self, video_id: str | None = None):
        """Yield original message dicts, oldest first, one row at a time."""
        sql = "SELECT raw_json FROM messages"
        params: tuple = ()
        if video_id:
            sql += " WHERE video_id = ?"
            params = (video_id,)
        sql += " ORDER BY id"
        self._lock.acquire()
        cur = None
        try:
            cur = self._conn.execute(sql, params)
            for (raw,) in cur:
                try:
                    entry = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if isinstance(entry, dict):
                    yield entry
        finally:
            if cur is not None:
                cur.close()
            self._lock.release()

    def load_messages(self, video_id: str | None = None) -> list[dict]:
        """Return the original message dicts, oldest first."""
        return list(self.iter_messages(video_id))

    def video_summaries(self) -> list[dict]:
        """Per-video row counts and time ranges, busiest first."""
        sql = """
        SELECT
            video_id,
            COUNT(*) AS messages,
            COUNT(DISTINCT user_id) AS users,
            MIN(datetime) AS first_datetime,
            MAX(datetime) AS last_datetime,
            MIN(video_offset_ms) AS first_offset_ms,
            MAX(video_offset_ms) AS last_offset_ms
        FROM messages
        GROUP BY video_id
        ORDER BY messages DESC
        """
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        keys = (
            "video_id",
            "messages",
            "users",
            "first_datetime",
            "last_datetime",
            "first_offset_ms",
            "last_offset_ms",
        )
        return [dict(zip(keys, row, strict=True)) for row in rows]

    def message_types(self, video_id: str | None = None) -> list[dict]:
        """Message-type counts, optionally scoped to one video."""
        sql = "SELECT message_type, COUNT(*) FROM messages"
        params: tuple = ()
        if video_id:
            sql += " WHERE video_id = ?"
            params = (video_id,)
        sql += " GROUP BY message_type ORDER BY COUNT(*) DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [{"message_type": t, "count": c} for t, c in rows]

    # -- state / resume --------------------------------------------------

    def get_state(self, key: str) -> dict[str, Any] | None:
        """Load a JSON blob from the meta table."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
        if not row or row[0] is None:
            return None
        try:
            data = json.loads(row[0])
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def set_state(self, key: str, value: dict[str, Any]) -> None:
        """Persist a JSON blob to the meta table (commits immediately)."""
        if self._readonly:
            raise sqlite3.OperationalError("database is read-only")
        payload = json.dumps(value, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, payload),
            )
            self._conn.commit()

    def get_resume_state(self, video_id: str) -> dict[str, Any] | None:
        return self.get_state(f"resume:{video_id}")

    def set_resume_state(self, video_id: str, state: dict[str, Any]) -> None:
        self.set_state(f"resume:{video_id}", state)
