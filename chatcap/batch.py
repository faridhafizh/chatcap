"""Batch processor for capturing multiple YouTube URLs in parallel."""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .app import ChatcapApp
from .comments import CommentScraper
from .storage import save_json_atomic
from .streaming import ChatStreamer
from .utils import make_filter, PLAIN_TYPES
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
    ):
        self.urls = urls
        self.comment_mode = comment_mode
        self.keywords = keywords
        self.users = users
        self.append = append
        self.max_workers = max_workers or (os.cpu_count() or 4)

        # Output file setup
        default_name = "my_comments.json" if comment_mode else "my_live_chat.json"
        self.output_file = output_file or default_name

        # Shared state
        self._stop = threading.Event()
        self._save_lock = threading.Lock()
        self._last_save = 0.0
        self._seen_ids: set[str] = set()
        self._filter = make_filter(keywords, users)
        self._saved: list[dict] = []
        self._count = 0
        self._url_status: dict[str, dict] = {}
        self._completed = 0
        self._errors: list[tuple[str, str]] = []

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

        # Load existing data if append mode
        if append:
            try:
                with open(self.output_file, "r", encoding="utf-8") as f:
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

    def _save(self, force: bool = False) -> None:
        """Write the JSON file (throttled to once a second unless forced)."""
        now = time.monotonic()
        if not force and now - self._last_save < 1.0:
            return
        with self._save_lock:
            self._last_save = now
            save_json_atomic(list(self._saved), self.output_file)

    def _handle_message(self, url: str, msg: dict) -> None:
        """Store, persist and display one message from a worker."""
        if self._stop.is_set():
            raise _Stop
        if not self._filter(msg):
            return
        mid = msg.get("message_id")
        with self._save_lock:
            if mid and mid in self._seen_ids:
                return
            if mid:
                self._seen_ids.add(mid)
            self._saved.append(msg)
            self._count += 1
            self._url_status[url]["count"] = self._url_status[url].get("count", 0) + 1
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

    def _worker(self, url: str) -> tuple[str, str | None]:
        """Worker function for a single URL. Returns (url, error_message or None)."""
        try:
            self._post_tui(("url_status", url, "running"))
            if self.comment_mode:
                scraper = CommentScraper(url, self._stop)
                scraper.run(lambda m: self._handle_message(url, m))
                reason = scraper.finished_reason
            else:
                streamer = ChatStreamer(url, self._stop)
                for msg in streamer.messages():
                    self._handle_message(url, msg)
                reason = streamer.finished_reason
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

        # Final save
        with self._save_lock:
            save_json_atomic(list(self._saved), self.output_file)


# Messages for TUI communication
from textual.message import Message


class BatchMessage(Message):
    """A new chat message from any stream."""

    def __init__(self, msg: dict) -> None:
        self.msg = msg
        super().__init__()


class BatchURLStatus(Message):
    """URL status update."""

    def __init__(self, url: str, status: str) -> None:
        self.url = url
        self.status = status
        super().__init__()


class BatchError(Message):
    """Error from a worker."""

    def __init__(self, text: str) -> None:
        self.text = text
        super().__init__()