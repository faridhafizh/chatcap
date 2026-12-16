from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time

from rich.markup import escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Footer, Header, RichLog, Static

from .comments import CommentScraper
from .db import ChatDatabase, video_id_from_url
from .storage import load_resume_state, save_json_atomic, save_resume_state
from .streaming import ChatStreamer
from .utils import PLAIN_TYPES, make_filter, user_color
from .worker_control import _Stop


class ChatMessage(Message):
    """A new chat message."""

    def __init__(self, msg: dict) -> None:
        self.msg = msg
        super().__init__()


class StreamState(Message):
    """Stream lifecycle update: kind is 'running' | 'ended' | 'error'."""

    def __init__(self, kind: str, text: str = "") -> None:
        self.kind = kind
        self.text = text
        super().__init__()


class ChatcapApp(App):
    CSS = """
    Screen { layout: vertical; }

    #status {
        height: 1;
        background: $accent;
        color: $text;
        padding: 0 1;
        text-style: bold;
    }

    #log {
        border: round $primary;
        height: 1fr;
        padding: 0 1;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit", priority=True, show=True),
        Binding("ctrl+c", "quit", "Quit", priority=True, show=False),
        Binding("c", "clear", "Clear"),
    ]

    def __init__(
        self,
        video_url: str,
        output_file: str | None = None,
        comment_mode: bool = False,
        keywords: list[str] | None = None,
        users: list[str] | None = None,
        append: bool = False,
        db_path: str | None = None,
    ):
        super().__init__()
        self.video_url = video_url
        self.comment_mode = comment_mode
        self.db_path = db_path
        self.db: ChatDatabase | None = None
        if db_path:
            self.output_file = db_path
            self.db = ChatDatabase(db_path, video_id=video_id_from_url(video_url))
        else:
            self.output_file = output_file or (
                "my_comments.json" if comment_mode else "my_live_chat.json"
            )
        self.count = 0
        self.saved: list[dict] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ended = False
        self._save_lock = threading.Lock()
        self._last_save = 0.0
        self._seen_ids: set[str] = set()
        self._filter = make_filter(keywords, users)
        self._resume_state: dict | None = None
        self._streamer: ChatStreamer | None = None
        self._video_id = video_id_from_url(video_url)

        if append and not db_path:
            try:
                with open(self.output_file, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self.saved = list(data)
                    for m in self.saved:
                        mid = m.get("message_id") if isinstance(m, dict) else None
                        if mid:
                            self._seen_ids.add(mid)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                self.saved = []
                self._seen_ids = set()

        # Resume state: DB stores it in meta; JSON uses a sidecar file.
        if self.db is not None:
            self._resume_state = self.db.get_resume_state(self._video_id)
        elif append:
            self._resume_state = load_resume_state(self.output_file)

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Vertical(
            Static(
                "Fetching comments…" if self.comment_mode else "Connecting to chat…",
                id="status",
            ),
            RichLog(
                id="log",
                markup=False,
                wrap=True,
                highlight=False,
                max_lines=5000,
                auto_scroll=True,
            ),
        )
        yield Footer()

    def on_mount(self) -> None:
        self.title = (
            "Chatcap · Comments" if self.comment_mode else "Chatcap · Live Chat"
        )
        self.sub_title = self.video_url
        self._thread = threading.Thread(
            target=self._worker, name="yt_worker", daemon=True
        )
        self._thread.start()

    def _save_resume_state(self) -> None:
        state = self._streamer.state if self._streamer else None
        if not state:
            return
        if self.db is not None:
            self.db.set_resume_state(self._video_id, state)
        else:
            # Save sidecar so `--append` can resume after a crash/interruption.
            save_resume_state(self.output_file, state)

    def _save(self, force: bool = False) -> None:
        """Persist pending data (throttled to once a second unless forced)."""
        now = time.monotonic()
        if not force and now - self._last_save < 1.0:
            return
        with self._save_lock:
            self._last_save = now
            if self.db is not None:
                self.db.flush()
            else:
                save_json_atomic(list(self.saved), self.output_file)
            with contextlib.suppress(Exception):
                self._save_resume_state()

    def _handle(self, msg: dict) -> None:
        """Store, persist and display one message (called from the worker thread)."""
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
            if self.db is None:
                self.saved.append(msg)
        if self.db is not None:
            try:
                self.db.insert(msg)
            except sqlite3.Error as e:
                self.post_message(
                    StreamState("error", f"Could not write database: {e}")
                )
                self._stop.set()
                raise _Stop from e
        try:
            self._save()
        except OSError as e:
            self.post_message(StreamState("error", f"Could not save file: {e}"))
            self._stop.set()
            raise _Stop from e
        self.post_message(ChatMessage(msg))

    def _worker(self) -> None:
        try:
            self.post_message(StreamState("running"))
            if self.comment_mode:
                scraper = CommentScraper(self.video_url, self._stop)
                scraper.run(self._handle)
                reason = scraper.finished_reason
            else:
                streamer = ChatStreamer(
                    self.video_url,
                    self._stop,
                    resume_state=self._resume_state,
                    on_state=lambda s: None,
                )
                self._streamer = streamer
                for msg in streamer.messages():
                    self._handle(msg)
                reason = streamer.finished_reason
            if not self._stop.is_set():
                self.post_message(StreamState("ended", reason))
        except _Stop:
            pass
        except Exception as e:  # noqa: BLE001 — surface everything to the UI
            if not self._stop.is_set():
                self.post_message(StreamState("error", str(e) or type(e).__name__))
        finally:
            with contextlib.suppress(Exception):
                self._save(force=True)

    def on_chat_message(self, event: ChatMessage) -> None:
        self._add_message(event.msg)

    def on_stream_state(self, event: StreamState) -> None:
        if event.kind == "running":
            self._set_status(self._live_status())
        elif event.kind == "ended":
            self._ended = True
            extra = f" {event.text}" if event.text else ""
            what = "Done." if self.comment_mode else "Stream ended."
            unit = "comments" if self.comment_mode else "messages"
            self._set_status(
                f"✅ {what}{extra} {self.count} {unit} saved → {self.output_file}"
            )
        elif event.kind == "error":
            self._ended = True
            self._show_error(event.text)

    def _live_status(self) -> str:
        if self.comment_mode:
            return f"▶ Scraping · {self.count} comments · saving → {self.output_file}"
        return f"▶ Live · {self.count} messages · saving → {self.output_file}"

    def _add_message(self, msg: dict) -> None:
        self.count += 1
        user = msg.get("user_display_name") or msg.get("author") or "?"
        comment = msg.get("comment") or msg.get("message") or ""
        mtype = (msg.get("message_type") or "text").lower()

        line = Text()

        ts = msg.get("timestamp")
        if ts:
            line.append(f"[{ts}] ", style="dim")

        if mtype == "comment":
            if msg.get("is_reply"):
                line.append("↳ ", style="dim")
            if msg.get("is_pinned"):
                line.append("📌 ")

        line.append(str(user), style=f"bold {user_color(str(user))}")
        if msg.get("author_is_uploader"):
            line.append(" (creator)", style="dim cyan")
        line.append(": ", style="dim")

        if mtype == "super_chat":
            line.append(comment, style="bold gold1")
            amount = msg.get("purchase_amount", "")
            if amount:
                line.append(f"  {amount}", style="bold on dark_goldenrod")
        elif mtype == "membership":
            line.append(comment, style="bright_green")
        else:
            line.append(comment, style="white")

        if mtype == "comment" and msg.get("like_count"):
            line.append(f"  👍 {msg['like_count']}", style="dim")

        if mtype not in PLAIN_TYPES:
            line.append(f"  [{mtype}]", style="dim italic yellow")

        self.query_one("#log", RichLog).write(line)
        if not self._ended:
            self._set_status(self._live_status())

    def _set_status(self, text: str) -> None:
        # Pass a Text object so '[' / ']' in filenames or errors aren't parsed as markup.
        self.query_one("#status", Static).update(Text(text))

    def _show_error(self, message: str) -> None:
        self._set_status(f"❌ Error: {message}")
        self.notify(escape(message), title="Error", severity="error", timeout=10)
        self.query_one("#log", RichLog).write(
            Text(f"ERROR: {message}", style="bold red")
        )

    def on_unmount(self) -> None:
        if self.db is not None:
            with contextlib.suppress(Exception):
                self.db.close()

    async def action_quit(self) -> None:
        self._stop.set()
        with contextlib.suppress(Exception):
            self._save(force=True)
        if self.db is not None:
            with contextlib.suppress(Exception):
                self.db.close()
        self.exit()

    def action_clear(self) -> None:
        self.query_one("#log", RichLog).clear()
        self.notify("Log cleared (messages are still being saved).", timeout=2)
