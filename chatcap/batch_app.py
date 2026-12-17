"""Unified TUI for batch processing multiple YouTube URLs."""

from __future__ import annotations

import contextlib
import threading
from concurrent.futures import ThreadPoolExecutor

from rich.markup import escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import HorizontalScroll, Vertical
from textual.widgets import Footer, Header, RichLog, Static

from .batch_messages import BatchError, BatchMessage, BatchURLStatus
from .utils import PLAIN_TYPES, user_color


class BatchApp(App):
    """Unified TUI for capturing multiple YouTube streams."""

    CSS = """
    Screen { layout: vertical; }

    #status {
        height: 1;
        background: $accent;
        color: $text;
        padding: 0 1;
        text-style: bold;
    }

    #batch-strip {
        height: 3;
        border: round $primary;
        padding: 0 1;
        margin-bottom: 1;
    }

    #log {
        border: round $primary;
        height: 1fr;
        padding: 0 1;
    }

    .batch-pill {
        width: auto;
        min-width: 18;
        height: 1;
        padding: 0 1;
        margin-right: 1;
    }

    .batch-pill.running {
        background: $success 35%;
        text-style: bold;
    }

    .batch-pill.ended {
        background: $warning 35%;
    }

    .batch-pill.error {
        background: $error 50%;
        text-style: bold;
    }

    .batch-pill.pending {
        color: $text-muted;
    }

    #main-container {
        layout: vertical;
        height: 1fr;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit", priority=True, show=True),
        Binding("ctrl+c", "quit", "Quit", priority=True, show=False),
        Binding("c", "clear", "Clear"),
    ]

    def __init__(
        self,
        processor,
        urls: list[str],
        comment_mode: bool,
        output_file: str,
    ):
        super().__init__()
        self.processor = processor
        self.urls = urls
        self.comment_mode = comment_mode
        self.output_file = output_file
        self._executor: ThreadPoolExecutor | None = None
        self._futures = {}
        self._completed = 0
        self._total = len(urls)

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Vertical(id="main-container"):
            with HorizontalScroll(id="batch-strip"):
                for url in self.urls:
                    from .downloader import _Downloader

                    dl = _Downloader()
                    vid = dl.extract_video_id(url) or url
                    yield Static(
                        f"◌ {vid} · 0",
                        id=f"strip-{vid}",
                        classes="batch-pill pending",
                    )
            yield Static(
                (
                    "Starting batch capture…"
                    if not self.comment_mode
                    else "Starting batch comment scrape…"
                ),
                id="status",
            )
            yield RichLog(
                id="log",
                markup=False,
                wrap=True,
                highlight=False,
                max_lines=10000,
                auto_scroll=True,
            )
        yield Footer()

    def on_mount(self) -> None:
        mode = getattr(self.processor, "mode", None)
        if mode == "auto":
            self.title = "Chatcap · Batch · AUTO"
        elif self.comment_mode:
            self.title = "Chatcap · Batch Comments"
        else:
            self.title = "Chatcap · Batch Live Chat"
        self.sub_title = f"{self._total} URLs → {self.output_file}"
        self._start_workers()

    _PILL_ICONS = {"pending": "◌", "running": "●", "ended": "✅", "error": "❌"}

    def _pill_text(self, vid: str, state: str, count: int) -> str:
        icon = self._PILL_ICONS.get(state, "·")
        return f"{icon} {vid} · {count}"

    def _start_workers(self) -> None:
        """Start worker threads for each URL."""
        self._executor = ThreadPoolExecutor(max_workers=self.processor.max_workers)
        for url in self.urls:
            future = self._executor.submit(self.processor._worker, url)
            self._futures[future] = url

        # Monitor completion in a separate thread
        threading.Thread(target=self._monitor_workers, daemon=True).start()

    def _monitor_workers(self) -> None:
        """Monitor worker completion."""
        for future in self._futures:
            # Errors are already reported by the worker itself.
            with contextlib.suppress(Exception):
                future.result()
            self._completed += 1
            self.call_from_thread(self._check_completion)

    def _check_completion(self) -> None:
        """Check if all workers are done."""
        running = sum(1 for f in self._futures if not f.done())
        if running == 0 and self._completed >= self._total:
            self._all_done()

    def _all_done(self) -> None:
        """All workers completed."""
        if self._executor:
            self._executor.shutdown(wait=False)
        error_count = len(self.processor._errors)
        if error_count:
            self._set_status(
                f"⚠ Done with {error_count} error(s). {self.processor._count} messages saved → {self.output_file}"
            )
        else:
            what = "comments" if self.comment_mode else "messages"
            self._set_status(
                f"✅ Done. {self.processor._count} {what} saved → {self.output_file}"
            )

    def on_batch_message(self, event: BatchMessage) -> None:
        self._add_message(event.msg)

    def on_batch_url_status(self, event: BatchURLStatus) -> None:
        self._update_url_status(event.url, event.status)

    def on_batch_error(self, event: BatchError) -> None:
        self._show_error(event.text)

    def _update_url_status(self, url: str, status: str) -> None:
        from .downloader import _Downloader

        dl = _Downloader()
        vid = dl.extract_video_id(url) or url
        widget = self.query_one(f"#strip-{vid}", Static)
        state = status.split(":")[0]  # "running", "ended", "error", "pending"
        widget.classes = f"batch-pill {state}"
        count = self.processor._url_status[url].get("count", 0)
        widget.update(Text(self._pill_text(vid, state, count)))
        self._set_status(self._live_status())

    def _refresh_pill_count(self, source_url: str) -> None:
        from .downloader import _Downloader

        if not source_url:
            return
        dl = _Downloader()
        vid = dl.extract_video_id(source_url)
        if not vid:
            return
        with contextlib.suppress(Exception):
            widget = self.query_one(f"#strip-{vid}", Static)
            state = next(
                (
                    c
                    for c in ("running", "ended", "error", "pending")
                    if c in widget.classes
                ),
                "running",
            )
            count = self.processor._url_status.get(source_url, {}).get("count", 0)
            widget.update(Text(self._pill_text(vid, state, count)))

    def _live_status(self) -> str:
        running = sum(1 for f in self._futures if not f.done())
        return f"▶ Running: {running}/{self._total} · {self.processor._count} messages · saving → {self.output_file}"

    def _add_message(self, msg: dict) -> None:
        user = msg.get("user_display_name") or msg.get("author") or "?"
        comment = msg.get("comment") or msg.get("message") or ""
        mtype = (msg.get("message_type") or "text").lower()
        source_url = msg.get("_source_url", "")
        from .downloader import _Downloader

        dl = _Downloader()
        source_vid = dl.extract_video_id(source_url) or source_url[:20]

        line = Text()

        ts = msg.get("timestamp")
        if ts:
            line.append(f"[{ts}] ", style="dim")

        if mtype == "comment":
            if msg.get("is_reply"):
                line.append("↳ ", style="dim")
            if msg.get("is_pinned"):
                line.append("📌 ")

        # Prefix with source video ID
        line.append(f"[{source_vid}] ", style="dim cyan")
        line.append(str(user), style=f"bold {self._user_color(str(user))}")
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
        self._refresh_pill_count(source_url)
        if not hasattr(self, "_all_done_called"):
            self._set_status(self._live_status())

    def _user_color(self, user: str) -> str:
        """Deterministic color for a user."""
        return user_color(user)

    def _set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(Text(text))

    def _show_error(self, message: str) -> None:
        self._set_status(f"❌ Error: {message}")
        self.notify(escape(message), title="Error", severity="error", timeout=10)
        self.query_one("#log", RichLog).write(
            Text(f"ERROR: {message}", style="bold red")
        )

    async def action_quit(self) -> None:
        self.processor._stop.set()
        if self._executor:
            self._executor.shutdown(wait=False, cancel_futures=True)
        with contextlib.suppress(Exception):
            self.processor._save(force=True)
        self.exit()

    def action_clear(self) -> None:
        self.query_one("#log", RichLog).clear()
        self.notify("Log cleared (messages are still being saved).", timeout=2)
