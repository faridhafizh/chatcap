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
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Resize
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, Label, RichLog, Static

from .capture import run_capture
from .db import ChatDatabase, video_id_from_url
from .exporters import export_messages
from .sentiment import classify_message
from .storage import load_resume_state, save_json_atomic, save_resume_state
from .streaming import ChatStreamer
from .utils import PLAIN_TYPES, is_shorts_url, make_filter, user_color
from .video_mode import MODE_AUTO, MODE_COMMENTS, detect_mode, normalize_mode
from .worker_control import _Stop

_THEME_CYCLE = (
    "textual-dark",
    "textual-light",
    "nord",
    "dracula",
    "catppuccin-mocha",
    "gruvbox",
)
_EXPORT_FORMATS = ("json", "csv", "md", "html")
_KIND_ICONS = {
    "live": "🔴 LIVE",
    "replay": "⏪ REPLAY",
    "shorts": "🩳 SHORTS",
    "regular": "🎬 REGULAR",
    "upcoming_premiere": "🗓 PREMIERE",
    "unknown": "? UNKNOWN",
}


class HelpScreen(ModalScreen[None]):
    """Keyboard-help overlay (``?``)."""

    CSS = """
    HelpScreen { align: center middle; }
    #help-card {
        width: 64; max-width: 95%;
        border: round $primary; background: $surface;
        padding: 1 2; height: auto;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="help-card"):
            yield Label("Chatcap — keyboard shortcuts", id="help-title")
            yield Static(
                "q / Ctrl+C   Quit (data is saved first)\n"
                "c            Clear the on-screen log (saved data kept)\n"
                "h            Show/hide the info sidebar\n"
                "t            Cycle theme (dark/light/…)\n"
                "e            Toggle the Export menu (JSON/CSV/MD/HTML)\n"
                "f            Toggle follow-latest (timeline scrubber)\n"
                "[ / ] or ←/→ Jump timeline cursor (prev/next message)\n"
                "Home / End   Jump to oldest/newest captured message\n"
                "?            This help\n"
                "Esc          Close this help"
            )

    def on_key(self, event) -> None:  # noqa: ANN001 - textual handler
        if event.key in ("escape", "q", "?"):
            self.dismiss(None)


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

    #body { layout: horizontal; height: 1fr; }

    #sidebar {
        width: 38;
        border: round $primary;
        padding: 0 1;
        margin-right: 1;
    }

    #sidebar-title { text-style: bold; height: 1; }
    #video-info { height: auto; }
    #stats { height: auto; }
    #chart { height: auto; }
    #sentiment { height: auto; }

    #export-btn { width: 100%; }
    #export-menu { height: auto; display: none; margin-bottom: 1; }
    #export-menu.visible { display: block; }
    /* NOTE: do not set height/min-height on Buttons — a forced 1-row height
       clips the label (content height becomes 0 and the text vanishes). */
    #export-menu Button { width: 100%; margin-bottom: 0; }

    #main { layout: vertical; width: 1fr; }

    #status {
        height: 1;
        background: $accent;
        color: $text;
        padding: 0 1;
        text-style: bold;
    }

    #timeline {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        background: $surface;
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
        Binding("h", "toggle_sidebar", "Sidebar"),
        Binding("t", "cycle_theme", "Theme"),
        Binding("e", "toggle_export", "Export"),
        Binding("f", "toggle_follow", "Follow"),
        Binding("left_square_bracket", "timeline_prev", "Prev", show=False),
        Binding("right_square_bracket", "timeline_next", "Next", show=False),
        Binding("left", "timeline_prev", "Prev", show=False),
        Binding("right", "timeline_next", "Next", show=False),
        Binding("home", "timeline_home", "Start", show=False),
        Binding("end", "timeline_end", "End", show=False),
        Binding("?", "help", "Help"),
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
        mode: str | None = None,
        auto_fallback: bool = True,
    ):
        super().__init__()
        self.video_url = video_url
        self.mode = normalize_mode(mode, comment_mode=comment_mode)
        self.auto_fallback = auto_fallback
        self.is_shorts = is_shorts_url(video_url)
        # Concrete mode currently capturing; updated if run_capture falls back.
        self._active_mode = (
            MODE_COMMENTS
            if self.mode == MODE_COMMENTS or (self.mode == MODE_AUTO and self.is_shorts)
            else "live"
        )
        self.comment_mode = self._active_mode == MODE_COMMENTS
        self.db_path = db_path
        self.db: ChatDatabase | None = None
        if db_path:
            self.output_file = db_path
            self.db = ChatDatabase(db_path, video_id=video_id_from_url(video_url))
        else:
            self.output_file = output_file or (
                "my_comments.json" if self.comment_mode else "my_live_chat.json"
            )
        self.count = 0
        self.saved: list[dict] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ended = False
        self._save_lock = threading.Lock()
        self._last_save = 0.0
        self._save_interval = 1.0
        self._seen_ids: set[str] = set()
        # Sidebar statistics (updated in _handle, rendered on the UI thread).
        self._stat_likes = 0
        self._stat_super = 0
        self._stat_replies = 0
        self._stat_memberships = 0
        self._stat_users: set[str] = set()
        # Offline sentiment aggregates (label counts + compound-score sum).
        self._stat_sent_pos = 0
        self._stat_sent_neg = 0
        self._stat_sent_neu = 0
        self._stat_sent_compound = 0.0
        self._detected_text = ""
        self._sidebar_manual_hidden = False
        self._last_sidebar_render = 0.0
        self._theme_idx = 0
        self._filter = make_filter(keywords, users)
        self._resume_state: dict | None = None
        self._streamer: ChatStreamer | None = None
        self._video_id = video_id_from_url(video_url)
        # Timeline scrubber state (UI thread only).
        self._timeline: list[dict] = []
        self._timeline_cursor: int = -1
        self._follow_latest = True
        self._last_timeline_render = 0.0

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

        for prior in self.saved:
            self._accumulate_stats(prior)

    def _accumulate_stats(self, msg: dict) -> None:
        with contextlib.suppress(TypeError, ValueError):
            self._stat_likes += int(msg.get("like_count") or 0)
        mtype = (msg.get("message_type") or "").lower()
        if mtype == "super_chat":
            self._stat_super += 1
        elif mtype == "membership":
            self._stat_memberships += 1
        if msg.get("is_reply"):
            self._stat_replies += 1
        uid = (
            msg.get("user_id") or msg.get("user_handle") or msg.get("user_display_name")
        )
        if uid:
            self._stat_users.add(str(uid))
        sent = msg.get("_sentiment")
        if not isinstance(sent, dict):
            # Resumed/older captures have no sentiment yet — score them now.
            sent = classify_message(msg) or None
        if isinstance(sent, dict) and sent:
            label = sent.get("label")
            if label == "POSITIVE":
                self._stat_sent_pos += 1
            elif label == "NEGATIVE":
                self._stat_sent_neg += 1
            elif label == "NEUTRAL":
                self._stat_sent_neu += 1
            else:
                label = None
            if label is not None:
                with contextlib.suppress(TypeError, ValueError):
                    self._stat_sent_compound += float(sent.get("compound") or 0.0)

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        if self.mode == MODE_AUTO:
            initial = "Detecting video type…"
        elif self.comment_mode:
            initial = (
                "Fetching Shorts comments…" if self.is_shorts else "Fetching comments…"
            )
        else:
            initial = (
                "Connecting to Shorts chat…"
                if self.is_shorts
                else "Connecting to chat…"
            )
        with Horizontal(id="body"):
            with VerticalScroll(id="sidebar"):
                yield Static("Video", id="sidebar-title")
                yield Static("", id="video-info")
                yield Static("", id="stats")
                yield Static("", id="chart")
                yield Static("", id="sentiment")
                yield Button("Export ▾ (E)", id="export-btn")
                with Vertical(id="export-menu"):
                    for fmt in _EXPORT_FORMATS:
                        yield Button(
                            fmt.upper(), id=f"export-{fmt}", classes="export-item"
                        )
            with Vertical(id="main"):
                yield Static(
                    initial,
                    id="status",
                )
                yield Static("", id="timeline")
                yield RichLog(
                    id="log",
                    markup=False,
                    wrap=True,
                    highlight=False,
                    max_lines=5000,
                    auto_scroll=True,
                )
        yield Footer()

    def on_mount(self) -> None:
        if self.mode == MODE_AUTO:
            label = "Auto"
        elif self.comment_mode:
            label = "Comments"
        else:
            label = "Live Chat"
        if self.is_shorts:
            label = f"Shorts · {label}"
        self.title = f"Chatcap · {label}"
        self.sub_title = self.video_url
        self._render_sidebar(force=True)
        self._thread = threading.Thread(
            target=self._worker, name="yt_worker", daemon=True
        )
        self._thread.start()

    # -- sidebar ------------------------------------------------------------

    def _mode_label(self) -> str:
        if self.mode == MODE_AUTO:
            base = self._detected_text or "detecting…"
            return f"AUTO · {base}"
        return "Comments" if self.comment_mode else "Live Chat"

    @staticmethod
    def _bar(value: int, width: int = 14) -> str:
        return "█" * value + "░" * max(0, width - value)

    def _render_sidebar(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_sidebar_render < 0.5:
            return
        self._last_sidebar_render = now
        with contextlib.suppress(Exception):
            info = Text()
            info.append(f"ID: {self._video_id}\n", style="dim")
            kind = "Shorts" if self.is_shorts else "Video"
            info.append(f"{kind} · {self._mode_label()}\n")
            info.append(f"{self.video_url}\n", style="dim")
            info.append(f"saved → {self.output_file}", style="dim")
            self.query_one("#video-info", Static).update(info)

            stats = Text()
            stats.append("Messages   ", style="dim")
            stats.append(f"{self.count}\n", style="bold")
            stats.append("Active users", style="dim")
            stats.append(f" {len(self._stat_users)}\n")
            stats.append("Likes ❤    ", style="dim")
            stats.append(f"{self._stat_likes}\n")
            stats.append("Super Chat 💎", style="dim")
            stats.append(f" {self._stat_super}\n")
            stats.append("Replies ↳  ", style="dim")
            stats.append(f"{self._stat_replies}\n")
            stats.append("Membership ", style="dim")
            stats.append(f"{self._stat_memberships}")
            self.query_one("#stats", Static).update(stats)

            rows = [
                ("❤ likes", self._stat_likes),
                ("💎 super", self._stat_super),
                ("↳ replies", self._stat_replies),
            ]
            peak = max((v for _label, v in rows), default=0) or 1
            chart = Text()
            chart.append("Activity\n", style="bold")
            for label, value in rows:
                filled = round(14 * value / peak) if value else 0
                chart.append(f"{label:<10} {self._bar(filled)} {value}\n")
            self.query_one("#chart", Static).update(chart)

            sent_total = self._stat_sent_pos + self._stat_sent_neg + self._stat_sent_neu
            sentiment = Text()
            sentiment.append("Sentiment\n", style="bold")
            if sent_total:
                sent_rows = [
                    ("😄 Positive", self._stat_sent_pos),
                    ("😞 Negative", self._stat_sent_neg),
                    ("😐 Neutral", self._stat_sent_neu),
                ]
                sent_peak = max((v for _label, v in sent_rows), default=0) or 1
                for label, value in sent_rows:
                    filled = round(14 * value / sent_peak) if value else 0
                    sentiment.append(f"{label:<11} {self._bar(filled)} {value}\n")
                avg = self._stat_sent_compound / sent_total
                sentiment.append("Avg score ", style="dim")
                sentiment.append(f"{avg:+.2f}", style="bold")
            else:
                sentiment.append("No scored comments yet", style="dim")
            self.query_one("#sentiment", Static).update(sentiment)

    def on_resize(self, event: Resize) -> None:
        # Responsive layout: one column on narrow terminals.
        with contextlib.suppress(Exception):
            sidebar = self.query_one("#sidebar")
            if event.size.width < 100:
                sidebar.display = False
            elif not self._sidebar_manual_hidden:
                sidebar.display = True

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
        """Persist pending data unless forced.

        Periodic saves are throttled to at least once a second, stretching
        adaptively when a save itself takes longer (a JSON dump of a growing
        buffer), so saving never monopolizes the worker thread. Periodic
        JSON writes are compact; the final forced save is pretty-printed.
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
                    list(self.saved),
                    self.output_file,
                    indent=2 if force else None,
                )
            with contextlib.suppress(Exception):
                self._save_resume_state()
            self._save_interval = min(
                30.0, max(1.0, 2.0 * (time.monotonic() - started))
            )

    def _handle(self, msg: dict) -> None:
        """Store, persist and display one message (called from the worker thread)."""
        if self._stop.is_set():
            raise _Stop
        if not self._filter(msg):
            return
        # Classify outside the save lock so the lock only guards the
        # list/set mutations, not a full lexicon scan per message.
        classify_message(msg)
        mid = msg.get("message_id")
        with self._save_lock:
            if mid and mid in self._seen_ids:
                return
            if mid:
                self._seen_ids.add(mid)
            if self.db is None:
                self.saved.append(msg)
            self._accumulate_stats(msg)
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

    def _streamer_factory(self, url, stop, *, resume_state=None, on_state=None):
        # Registered so periodic saves can persist resume state mid-capture.
        def _on_state(state):
            # Throttled save persists continuation/offset for robust resume.
            self._save(force=False)
            st = (state or {}).get("status") if isinstance(state, dict) else None
            if isinstance(st, str) and st:
                low = st.lower()
                if "hiccup" in low or "retry" in low:
                    with contextlib.suppress(Exception):
                        self.call_from_thread(
                            self._set_status,
                            f"⚠ {self._auto_badge()}{st} · saving → {self.output_file}",
                        )
                elif low in ("live", "replay") and not self._ended:
                    with contextlib.suppress(Exception):
                        self.call_from_thread(self._set_status, self._live_status())

        self._streamer = ChatStreamer(
            url, stop, resume_state=resume_state, on_state=_on_state
        )
        return self._streamer

    def _worker(self) -> None:
        try:
            self.post_message(StreamState("running"))

            def on_fallback(text: str, target_mode: str) -> None:
                self._active_mode = target_mode
                self.comment_mode = target_mode == MODE_COMMENTS
                self.post_message(StreamState("fallback", text))

            def detect(url: str):
                det = detect_mode(url)
                icon = _KIND_ICONS.get(det.kind, det.kind.upper())
                target = "Comments" if det.recommended_mode == MODE_COMMENTS else "Live"
                self.post_message(StreamState("detected", f"{icon} → {target}"))
                return det

            result = run_capture(
                self.video_url,
                self._stop,
                self._handle,
                mode=self.mode,
                auto_fallback=self.auto_fallback,
                resume_state=self._resume_state,
                on_fallback=on_fallback,
                detect_fn=detect,
                streamer_factory=self._streamer_factory,
            )
            self._active_mode = result.mode_used
            self.comment_mode = result.mode_used == MODE_COMMENTS
            reason = result.finished_reason
            if result.fell_back and reason:
                reason = f"(via {result.mode_used}) {reason}"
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
        elif event.kind == "detected":
            self._detected_text = event.text
            if not self._ended:
                self._set_status(self._live_status())
            self._render_sidebar(force=True)
        elif event.kind == "fallback":
            self._set_status(f"↪ {event.text}")
            self.notify(escape(event.text), title="Mode fallback", timeout=10)
            self.query_one("#log", RichLog).write(
                Text(f"FALLBACK: {event.text}", style="bold yellow")
            )
        elif event.kind == "ended":
            self._ended = True
            extra = f" {event.text}" if event.text else ""
            what = "Done." if self.comment_mode else "Stream ended."
            unit = "comments" if self.comment_mode else "messages"
            self._set_status(
                f"✅ {self._auto_badge()}{what}{extra} {self.count} {unit} saved → {self.output_file}"
            )
            self._render_sidebar(force=True)
        elif event.kind == "error":
            self._ended = True
            self._show_error(event.text)

    def _auto_badge(self) -> str:
        if self.mode != MODE_AUTO:
            return ""
        return f"[AUTO {self._detected_text}] " if self._detected_text else "[AUTO…] "

    def _live_status(self) -> str:
        badge = self._auto_badge()
        if self.comment_mode:
            return f"▶ {badge}Scraping · {self.count} comments · saving → {self.output_file}"
        return f"▶ {badge}Live · {self.count} messages · saving → {self.output_file}"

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

        log = self.query_one("#log", RichLog)
        line_index = len(log.lines)
        log.write(line)
        self._record_timeline_point(msg, line_index)
        if self._follow_latest:
            self._timeline_cursor = len(self._timeline) - 1
        if not self._ended:
            self._set_status(self._live_status())
        self._render_sidebar()
        self._render_timeline()

    # -- timeline scrubber ----------------------------------------------------

    @staticmethod
    def _msg_offset_ms(msg: dict) -> int | None:
        raw = msg.get("video_offset_ms")
        if raw is None or raw == "":
            return None
        try:
            return int(float(str(raw)))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _fmt_offset(ms: int | None) -> str:
        if ms is None:
            return "--:--:--"
        sign = "-" if ms < 0 else ""
        total = abs(ms) // 1000
        h = total // 3600
        m = (total % 3600) // 60
        s = total % 60
        return f"{sign}{h}:{m:02d}:{s:02d}"

    def _record_timeline_point(self, msg: dict, line_index: int) -> None:
        ts = str(msg.get("timestamp") or self._fmt_offset(self._msg_offset_ms(msg)))
        mtype = (msg.get("message_type") or "text").lower()
        notable = mtype in {"super_chat", "membership"} or bool(msg.get("is_pinned"))
        self._timeline.append(
            {
                "line": line_index,
                "offset_ms": self._msg_offset_ms(msg),
                "ts": ts,
                "notable": notable,
                "mtype": mtype,
            }
        )
        # Keep a bounded number of markers for memory; keep all notables + sparse samples.
        if len(self._timeline) > 12000:
            compact: list[dict] = []
            for i, item in enumerate(self._timeline):
                if item.get("notable") or i % 2 == 0:
                    compact.append(item)
            if compact:
                # Ensure cursor points at a valid surviving entry.
                cursor_line = None
                if 0 <= self._timeline_cursor < len(self._timeline):
                    cursor_line = self._timeline[self._timeline_cursor]["line"]
                self._timeline = compact
                if cursor_line is not None:
                    self._timeline_cursor = min(
                        range(len(self._timeline)),
                        key=lambda i: abs(self._timeline[i]["line"] - cursor_line),
                    )

    def _render_timeline(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_timeline_render < 0.25:
            return
        self._last_timeline_render = now
        with contextlib.suppress(Exception):
            width = max(10, (self.size.width or 100) - 46)
            total = len(self._timeline)
            if total == 0:
                self.query_one("#timeline", Static).update(
                    Text(
                        "Timeline: waiting for messages…  (f follow, [/] jump)",
                        style="dim",
                    )
                )
                return

            cur = (
                self._timeline_cursor
                if 0 <= self._timeline_cursor < total
                else total - 1
            )
            cur = max(0, min(cur, total - 1))
            pos = (
                int(round((cur / max(1, total - 1)) * (width - 1)))
                if total > 1
                else width - 1
            )
            bar = ["─"] * width
            # Mark notable points (superchat/membership/pinned).
            for idx, item in enumerate(self._timeline):
                if not item.get("notable"):
                    continue
                p = (
                    int(round((idx / max(1, total - 1)) * (width - 1)))
                    if total > 1
                    else width - 1
                )
                if 0 <= p < width:
                    bar[p] = "◆"
            if 0 <= pos < width:
                bar[pos] = "●"
            bar_text = "".join(bar)

            start_ts = self._timeline[0].get("ts") or "?"
            end_ts = self._timeline[-1].get("ts") or "?"
            cur_ts = self._timeline[cur].get("ts") or "?"
            follow = "FOLLOW" if self._follow_latest else "SCRUB"
            line = Text()
            line.append(
                f"Timeline {follow} ",
                style="bold cyan" if self._follow_latest else "bold yellow",
            )
            line.append(start_ts, style="dim")
            line.append(" [")
            line.append(bar_text, style="cyan")
            line.append("] ")
            line.append(end_ts, style="dim")
            line.append(f"  {cur + 1}/{total}", style="bold")
            line.append(f" @ {cur_ts}", style="dim")
            if self._timeline[cur].get("notable"):
                line.append("  ◆ notable", style="gold1")
            self.query_one("#timeline", Static).update(line)

    def _jump_timeline(self, index: int) -> None:
        if not self._timeline:
            return
        index = max(0, min(index, len(self._timeline) - 1))
        self._timeline_cursor = index
        self._follow_latest = False
        log = self.query_one("#log", RichLog)
        log.auto_scroll = False
        target = self._timeline[index]
        with contextlib.suppress(Exception):
            # Scroll to the recorded line. A small offset keeps context visible.
            y = max(0, int(target.get("line", 0)) - 1)
            log.scroll_to(y=y, animate=False)
        self._render_timeline(force=True)
        self._set_status(
            f"⏱ Timeline {index + 1}/{len(self._timeline)} @ {target.get('ts', '?')} · press f to follow latest"
        )

    def action_toggle_follow(self) -> None:
        self._follow_latest = not self._follow_latest
        log = self.query_one("#log", RichLog)
        log.auto_scroll = self._follow_latest
        if self._follow_latest and self._timeline:
            self._timeline_cursor = len(self._timeline) - 1
            with contextlib.suppress(Exception):
                log.scroll_end(animate=False)
        self._render_timeline(force=True)
        state = (
            "following latest messages"
            if self._follow_latest
            else "scrub mode (auto-scroll paused)"
        )
        self.notify(state, timeout=2)
        if not self._ended:
            self._set_status(self._live_status())

    def action_timeline_prev(self) -> None:
        if not self._timeline:
            return
        if self._timeline_cursor < 0:
            self._timeline_cursor = len(self._timeline) - 1
        self._jump_timeline(self._timeline_cursor - 1)

    def action_timeline_next(self) -> None:
        if not self._timeline:
            return
        if self._timeline_cursor < 0:
            self._timeline_cursor = 0
        if self._timeline_cursor >= len(self._timeline) - 1:
            # At end: resume follow.
            self._follow_latest = True
            self._timeline_cursor = len(self._timeline) - 1
            log = self.query_one("#log", RichLog)
            log.auto_scroll = True
            with contextlib.suppress(Exception):
                log.scroll_end(animate=False)
            self._render_timeline(force=True)
            if not self._ended:
                self._set_status(self._live_status())
            return
        self._jump_timeline(self._timeline_cursor + 1)

    def action_timeline_home(self) -> None:
        if self._timeline:
            self._jump_timeline(0)

    def action_timeline_end(self) -> None:
        if not self._timeline:
            return
        self._follow_latest = True
        self._timeline_cursor = len(self._timeline) - 1
        log = self.query_one("#log", RichLog)
        log.auto_scroll = True
        with contextlib.suppress(Exception):
            log.scroll_end(animate=False)
        self._render_timeline(force=True)
        if not self._ended:
            self._set_status(self._live_status())

    # -- export menu ----------------------------------------------------------

    def _toggle_export_menu(self, force: bool | None = None) -> None:
        menu = self.query_one("#export-menu")
        visible = force if force is not None else "visible" not in menu.classes
        menu.set_class(visible, "visible")
        if visible:
            # Keep all four format buttons in view on short terminals.
            with contextlib.suppress(Exception):
                self.query_one("#sidebar").scroll_end(animate=False)

    def _export_now(self, fmt: str) -> None:
        if self.db is not None:
            messages = self.db.load_messages(self._video_id)
        else:
            with self._save_lock:
                messages = list(self.saved)
        if not messages:
            self.notify("Nothing to export yet.", title="Export", timeout=4)
            return
        from pathlib import Path

        path = Path(self.output_file)
        out = path.with_name(f"{path.stem}-export.{fmt}")
        try:
            export_messages(messages, out, fmt)
        except Exception as e:  # noqa: BLE001 - surface to the user
            self.notify(str(e), title="Export failed", severity="error", timeout=8)
            return
        self.notify(f"Exported {len(messages)} messages → {out}", title="Export")
        self.query_one("#log", RichLog).write(
            Text(f"EXPORT: {len(messages)} messages → {out}", style="bold green")
        )
        self._toggle_export_menu(force=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "export-btn":
            self._toggle_export_menu()
        elif bid.startswith("export-"):
            self._export_now(bid.removeprefix("export-"))

    # -- actions --------------------------------------------------------------

    def action_toggle_sidebar(self) -> None:
        sidebar = self.query_one("#sidebar")
        # Textual reports a hidden widget's display as False.
        hidden = bool(sidebar.display)
        sidebar.display = "none" if hidden else "block"
        self._sidebar_manual_hidden = hidden

    def action_cycle_theme(self) -> None:
        available = [
            name for name in _THEME_CYCLE if name in self.available_themes
        ] or ["textual-dark"]
        self._theme_idx = (self._theme_idx + 1) % len(available)
        self.theme = available[self._theme_idx]
        self.notify(f"Theme: {self.theme}", timeout=2)

    def action_toggle_export(self) -> None:
        self._toggle_export_menu()

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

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
        self._timeline.clear()
        self._timeline_cursor = -1
        self._follow_latest = True
        self.query_one("#log", RichLog).auto_scroll = True
        self._render_timeline(force=True)
        self.notify("Log cleared (messages are still being saved).", timeout=2)
