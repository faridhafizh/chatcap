"""Batch processor for capturing multiple YouTube URLs in parallel."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time

from .batch_messages import BatchError, BatchMessage, BatchURLStatus
from .capture import run_capture
from .db import ChatDatabase
from .sentiment import classify_message
from .storage import load_resume_state, save_json_atomic, save_resume_state
from .streaming import ChatStreamer
from .utils import make_filter
from .video_mode import normalize_mode
from .worker_control import _Stop


class BatchProcessor:
    """Process multiple URLs in parallel with a unified TUI."""

    def __init__(
        self,
        urls: list[str],
        output_file: str | None = None,
        comment_mode: bool = False,
        keywords: list[str] | None = None,
        users: list[str] | None = None,
        append: bool = False,
        max_workers: int = 0,
        db_path: str | None = None,
        mode: str | None = None,
        auto_fallback: bool = True,
    ):
        self.urls = urls
        self.mode = normalize_mode(mode, comment_mode=comment_mode)
        self.auto_fallback = auto_fallback
        self.comment_mode = self.mode == "comments"
        self.keywords = keywords
        self.users = users
        self.append = append
        # Cap default workers: each worker may spawn a yt-dlp subprocess
        # (~100 MB+), so core-count parallelism oversubscribes memory.
        self.max_workers = max_workers or min(os.cpu_count() or 4, 4)

        # Output setup: SQLite replaces JSON when --db is given.
        self.db_path = db_path
        self.db: ChatDatabase | None = None
        if db_path:
            self.output_file = db_path
            self.db = ChatDatabase(db_path)
        else:
            default_name = (
                "my_comments.json" if self.comment_mode else "my_live_chat.json"
            )
            self.output_file = output_file or default_name

        # Shared state
        self._stop = threading.Event()
        self._save_lock = threading.Lock()
        self._last_save = 0.0
        self._save_interval = 1.0
        self._seen_ids: set[str] = set()
        self._filter = make_filter(keywords, users)
        self._saved: list[dict] = []
        self._count = 0
        self._url_status: dict[str, dict] = {}
        self._completed = 0
        self._errors: list[tuple[str, str]] = []
        self._resume_states: dict[str, dict] = {}
        self._streamers: dict[str, ChatStreamer] = {}

        # Initialize URL status
        for url in urls:
            from .downloader import _Downloader

            dl = _Downloader()
            vid = dl.extract_video_id(url) or url
            self._url_status[url] = {
                "video_id": vid,
                "status": "pending",
                "count": 0,
                "error": None,
            }

        # Load existing data if append mode (JSON only; SQLite dedupes itself)
        if append and not db_path:
            try:
                with open(self.output_file, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self._saved = list(data)
                    for m in self._saved:
                        mid = m.get("message_id") if isinstance(m, dict) else None
                        if mid:
                            self._seen_ids.add(mid)
                    self._count = len(self._saved)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                self._saved = []
                self._seen_ids = set()
                self._count = 0

        # Resume state per video.
        if self.db is not None:
            for url, st in self._url_status.items():
                vid = st.get("video_id")
                if vid:
                    rs = self.db.get_resume_state(str(vid))
                    if rs:
                        self._resume_states[url] = rs
        elif append:
            sidecar = load_resume_state(self.output_file)
            if sidecar:
                # New format: {"videos": {"vid": {...}}}; legacy: single state dict.
                videos = sidecar.get("videos")
                if isinstance(videos, dict):
                    by_vid = {k: v for k, v in videos.items() if isinstance(v, dict)}
                elif isinstance(sidecar.get("video_id"), str):
                    by_vid = {sidecar["video_id"]: sidecar}
                else:
                    by_vid = {}
                for url, st in self._url_status.items():
                    vid = st.get("video_id")
                    if vid and isinstance(by_vid.get(str(vid)), dict):
                        self._resume_states[url] = by_vid[str(vid)]

    def _save_resume_states(self) -> None:
        if self.db is not None:
            for url, streamer in list(self._streamers.items()):
                vid = self._url_status.get(url, {}).get("video_id")
                if vid and streamer.state:
                    self.db.set_resume_state(str(vid), streamer.state)
            return

        videos: dict[str, dict] = {}
        for url, streamer in list(self._streamers.items()):
            vid = self._url_status.get(url, {}).get("video_id")
            if vid and streamer.state:
                videos[str(vid)] = streamer.state
        if videos:
            save_resume_state(self.output_file, {"videos": videos})

    def _save(self, force: bool = False) -> None:
        """Persist pending data unless forced.

        Periodic saves are throttled to at least once a second, stretching
        adaptively when a save itself takes longer (a JSON dump of a growing
        buffer), so saving never monopolizes a worker thread. Periodic JSON
        writes are compact; the final forced save is pretty-printed.
        """
        now = time.monotonic()
        if not force and now - self._last_save < self._save_interval:
            return
        with self._save_lock:
            started = time.monotonic()
            self._last_save = started
            if self.db is not None:
                self.db.flush()
            else:
                save_json_atomic(
                    list(self._saved), self.output_file, indent=2 if force else None
                )
            with contextlib.suppress(Exception):
                self._save_resume_states()
            self._save_interval = min(
                30.0, max(1.0, 2.0 * (time.monotonic() - started))
            )

    def _handle_message(self, url: str, msg: dict) -> None:
        """Store, persist and display one message from a worker."""
        if self._stop.is_set():
            raise _Stop
        if not self._filter(msg):
            return
        # Classify outside the save lock: workers then don't serialize on
        # another worker's lexicon scan while holding the shared lock.
        classify_message(msg)
        mid = msg.get("message_id")
        with self._save_lock:
            if mid and mid in self._seen_ids:
                return
            if mid:
                self._seen_ids.add(mid)
            if self.db is None:
                self._saved.append(msg)
            self._count += 1
            self._url_status[url]["count"] = self._url_status[url].get("count", 0) + 1
        if self.db is not None:
            try:
                self.db.insert(msg, video_id=self._url_status[url].get("video_id"))
            except sqlite3.Error as e:
                self._post_tui(("error", f"Could not write database: {e}"))
                self._stop.set()
                raise _Stop from e
        try:
            self._save()
        except OSError as e:
            self._post_tui(("error", f"Could not save file: {e}"))
            self._stop.set()
            raise _Stop from e
        # Add source URL for TUI display only (not persisted)
        display_msg = dict(msg)
        display_msg["_source_url"] = url
        self._post_tui(("message", display_msg))

    def _post_tui(self, event: tuple) -> None:
        """Post event to TUI (called from worker threads)."""
        if hasattr(self, "_app") and self._app:
            if event[0] == "message":
                self._app.post_message(BatchMessage(event[1]))
            elif event[0] == "url_status":
                self._app.post_message(BatchURLStatus(event[1], event[2]))
            elif event[0] == "error":
                self._app.post_message(BatchError(event[1]))

    def _streamer_factory(self, url, stop, *, resume_state=None, on_state=None):
        streamer = ChatStreamer(url, stop, resume_state=resume_state, on_state=on_state)
        with self._save_lock:
            self._streamers[url] = streamer
        return streamer

    def _worker(self, url: str) -> tuple[str, str | None]:
        """Worker function for a single URL. Returns (url, error_message or None)."""
        try:
            self._post_tui(("url_status", url, "running"))

            def on_fallback(text: str, _target_mode: str) -> None:
                self._post_tui(("url_status", url, f"fallback: {text}"))

            result = run_capture(
                url,
                self._stop,
                lambda m: self._handle_message(url, m),
                mode=self.mode,
                auto_fallback=self.auto_fallback,
                resume_state=self._resume_states.get(url),
                on_fallback=on_fallback,
                streamer_factory=self._streamer_factory,
            )
            reason = result.finished_reason
            if result.fell_back and reason:
                reason = f"(via {result.mode_used}) {reason}"
            if not self._stop.is_set():
                self._post_tui(("url_status", url, f"ended: {reason}"))
            return url, None
        except _Stop:
            return url, "Stopped"
        except Exception as e:
            error_msg = str(e) or type(e).__name__
            self._errors.append((url, error_msg))
            self._post_tui(("url_status", url, f"error: {error_msg}"))
            return url, error_msg

    def run(self) -> None:
        """Run the batch processor with unified TUI."""
        from .batch_app import BatchApp

        self._app = BatchApp(
            processor=self,
            urls=self.urls,
            comment_mode=self.comment_mode,
            output_file=self.output_file,
        )
        self._app.run()

        # Let any worker still finishing its current message exit before the
        # database is closed.
        executor = getattr(self._app, "_executor", None)
        if executor is not None:
            with contextlib.suppress(Exception):
                executor.shutdown(wait=True)

        # Final save
        if self.db is not None:
            with contextlib.suppress(Exception):
                self._save_resume_states()
            self.db.close()
        else:
            with self._save_lock:
                save_json_atomic(list(self._saved), self.output_file)
                with contextlib.suppress(Exception):
                    self._save_resume_states()
