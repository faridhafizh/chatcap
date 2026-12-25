"""Windows desktop GUI for Chatcap (PySide6, falling back to PyQt6).

Run with ``chatcap --gui``, ``chatcap-gui``, or ``python -m chatcap.gui``.
Install the Qt bindings with ``pip install -e ".[gui]"`` (PySide6-Essentials).

The GUI reuses the exact capture pipeline as the TUI/CLI
(``run_capture`` -> live streamer / comment scraper, SQLite/JSON storage,
resume state, sentiment, exporters, analytics); only presentation differs.
Capture runs on a ``QThread`` worker so the window stays responsive, and
finished/stopped captures persist data exactly like the TUI does.
"""

from __future__ import annotations

import contextlib
import html
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path

try:  # Prefer PySide6 (LGPL wheels); fall back to PyQt6.
    from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QPainter
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QProgressBar,
        QPushButton,
        QSpinBox,
        QSplitter,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )

    _QT_BACKEND = "PySide6"
except Exception:  # noqa: BLE001 - other Qt binding is still fine
    try:
        from PyQt6.QtCore import QObject, Qt, QThread, QTimer
        from PyQt6.QtCore import pyqtSignal as Signal
        from PyQt6.QtGui import QColor, QFont, QPainter
        from PyQt6.QtWidgets import (
            QApplication,
            QCheckBox,
            QComboBox,
            QFileDialog,
            QFormLayout,
            QGroupBox,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMainWindow,
            QMessageBox,
            QProgressBar,
            QPushButton,
            QSpinBox,
            QSplitter,
            QTableWidget,
            QTableWidgetItem,
            QTabWidget,
            QTextEdit,
            QVBoxLayout,
            QWidget,
        )

        _QT_BACKEND = "PyQt6"
    except Exception:  # noqa: BLE001
        QObject = QThread = Qt = QTimer = Signal = QApplication = None  # type: ignore[assignment]
        _QT_BACKEND = None

from .capture import run_capture
from .db import ChatDatabase, video_id_from_url
from .exporters import export_messages
from .gui_logic import SessionStats, format_message_html, message_text, parse_csv_values
from .sentiment import classify_message
from .storage import load_resume_state, save_json_atomic, save_resume_state
from .streaming import ChatStreamer
from .utils import make_filter
from .worker_control import _Stop

DARK_QSS = """
QMainWindow, QWidget { background: #1e1e24; color: #e6e6e6; }
QGroupBox { border: 1px solid #3a3a46; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #9ecbff; }
QLineEdit, QComboBox, QSpinBox, QTextEdit, QTableWidget {
    background: #262630; color: #e6e6e6; border: 1px solid #3a3a46; border-radius: 4px;
}
QPushButton {
    background: #2f6fed; color: white; border: none; border-radius: 4px; padding: 6px 14px;
}
QPushButton:hover { background: #4a86ff; }
QPushButton:disabled { background: #3a3a46; color: #8a8a96; }
QPushButton#stopBtn { background: #d33a2c; }
QPushButton#stopBtn:hover { background: #e85a4c; }
QHeaderView::section { background: #2c2c38; color: #e6e6e6; border: 1px solid #3a3a46; padding: 4px; }
QTabBar::tab { background: #2c2c38; color: #cccccc; padding: 6px 12px; }
QTabBar::tab:selected { background: #34344a; color: white; }
QProgressBar { background: #262630; border: 1px solid #3a3a46; border-radius: 3px; height: 12px; }
"""

_EXPORT_FORMATS = ("json", "csv", "md", "html")


def _require_qt() -> None:
    if _QT_BACKEND is None:
        raise SystemExit(
            "No Qt bindings found. Install the GUI extra first:\n"
            '    pip install -e ".[gui]"\n'
            "(installs PySide6-Essentials)"
        )


# ---------------------------------------------------------------------------
# Capture worker (runs on a QThread; talks to the UI only via signals)
# ---------------------------------------------------------------------------


class CaptureWorker(QObject):
    messageReceived = Signal(dict)
    existingLoaded = Signal(list)
    statusChanged = Signal(str)
    captureFinished = Signal(str)
    captureError = Signal(str)

    def __init__(self, config: dict) -> None:
        super().__init__()
        self.config = config
        self.stop_event = threading.Event()
        self.saved: list[dict] = []
        self._seen_ids: set[str] = set()
        self._save_lock = threading.Lock()
        self._last_save = 0.0
        self._save_interval = 1.0
        self._db: ChatDatabase | None = None
        self._streamer: ChatStreamer | None = None
        self._resume_state: dict | None = None
        self._video_id = video_id_from_url(config["url"])
        self._filter = make_filter(config.get("keywords"), config.get("users"))

    def request_stop(self) -> None:
        self.stop_event.set()

    # -- persistence -------------------------------------------------------

    def _save_resume_state(self) -> None:
        state = self._streamer.state if self._streamer else None
        if not state:
            return
        with contextlib.suppress(Exception):
            if self._db is not None:
                self._db.set_resume_state(self._video_id, state)
            elif self.config["storage"] == "json":
                save_resume_state(self.config["output_path"], state)

    def _save(self, force: bool = False) -> None:
        # Periodic saves: throttled ~1s, stretching adaptively when a save
        # itself takes longer; compact JSON periodically, pretty on force.
        now = time.monotonic()
        if not force and now - self._last_save < self._save_interval:
            return
        with self._save_lock:
            started = time.monotonic()
            self._last_save = started
            if self._db is not None:
                self._db.flush()
            else:
                save_json_atomic(
                    list(self.saved),
                    self.config["output_path"],
                    indent=2 if force else None,
                )
            self._save_resume_state()
            self._save_interval = min(
                30.0, max(1.0, 2.0 * (time.monotonic() - started))
            )

    def _handle(self, msg: dict) -> None:
        if self.stop_event.is_set():
            raise _Stop
        if not self._filter(msg):
            return
        classify_message(msg)
        mid = msg.get("message_id")
        with self._save_lock:
            if mid and mid in self._seen_ids:
                return
            if mid:
                self._seen_ids.add(mid)
            if self._db is None:
                self.saved.append(msg)
        if self._db is not None:
            try:
                self._db.insert(msg, video_id=self._video_id)
            except sqlite3.Error as e:
                self.captureError.emit(f"Could not write database: {e}")
                self.stop_event.set()
                raise _Stop from e
        try:
            self._save()
        except OSError as e:
            self.captureError.emit(f"Could not save file: {e}")
            self.stop_event.set()
            raise _Stop from e
        self.messageReceived.emit(dict(msg))

    def _streamer_factory(self, url, stop, *, resume_state=None, on_state=None):
        streamer = ChatStreamer(
            url,
            stop,
            resume_state=resume_state,
            on_state=lambda _s: self._save(force=False),
        )
        self._streamer = streamer
        return streamer

    # -- setup -------------------------------------------------------------

    def _setup_storage(self) -> None:
        cfg = self.config
        if cfg["storage"] == "db":
            watch = cfg.get("watch", False)
            initial_vid = None
            if not watch:
                initial_vid = self._video_id
            self._db = ChatDatabase(cfg["output_path"], video_id=initial_vid)
        if cfg.get("append") and cfg["storage"] == "json":
            path = Path(cfg["output_path"])
            if path.exists():
                with contextlib.suppress(OSError, ValueError):
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        self.saved = [m for m in data if isinstance(m, dict)]
                        for m in self.saved:
                            if m.get("message_id"):
                                self._seen_ids.add(str(m["message_id"]))
                        self.existingLoaded.emit([dict(m) for m in self.saved])
        if self._db is not None:
            self._resume_state = self._db.get_resume_state(self._video_id)
        elif cfg.get("append"):
            self._resume_state = load_resume_state(cfg["output_path"])

    # -- main loop ---------------------------------------------------------

    def run(self) -> None:
        cfg = self.config
        reason = ""
        try:
            self._setup_storage()
            watch = bool(cfg.get("watch"))
            interval = int(cfg.get("watch_interval") or 60)
            seen_live: set[str] = set()
            while not self.stop_event.is_set():
                capture_url = cfg["url"]
                if watch:
                    from .watch import resolve_live_status

                    try:
                        status = resolve_live_status(capture_url)
                    except Exception as e:  # noqa: BLE001 - watcher keeps trying
                        self.statusChanged.emit(f"Watch check failed: {e}")
                        if self.stop_event.wait(interval):
                            break
                        continue
                    if not (status.is_live and status.video_id):
                        vid = status.video_id or "no video"
                        self.statusChanged.emit(
                            f"Watching… not live ({vid}); next check in {interval}s"
                        )
                        if self.stop_event.wait(interval):
                            break
                        continue
                    capture_url = status.source_url or capture_url
                    if status.video_id in seen_live:
                        self.statusChanged.emit(
                            f"Watching… live video {status.video_id} already handled"
                        )
                        if self.stop_event.wait(interval):
                            break
                        continue
                    seen_live.add(status.video_id)
                    self._video_id = status.video_id
                    self.statusChanged.emit(
                        f"🔴 LIVE detected: {status.video_id} — starting capture"
                    )
                else:
                    self._video_id = video_id_from_url(capture_url)

                self.statusChanged.emit(f"▶ Capturing · saving → {cfg['output_path']}")

                def on_fallback(text: str, _target: str) -> None:
                    self.statusChanged.emit(f"↪ {text}")

                def on_state(state) -> None:
                    self._save(force=False)
                    st = (
                        (state or {}).get("status") if isinstance(state, dict) else None
                    )
                    if isinstance(st, str) and st:
                        low = st.lower()
                        if "hiccup" in low or "retry" in low:
                            self.statusChanged.emit(f"⚠ {st}")

                result = run_capture(
                    capture_url,
                    self.stop_event,
                    self._handle,
                    mode=cfg.get("mode") or "auto",
                    auto_fallback=bool(cfg.get("auto_fallback", True)),
                    resume_state=self._resume_state,
                    on_state=on_state,
                    on_fallback=on_fallback,
                    streamer_factory=self._streamer_factory,
                )
                if result.streamer is not None:
                    self._streamer = result.streamer
                reason = result.finished_reason or ""
                if result.fell_back and reason:
                    reason = f"(via {result.mode_used}) {reason}"

                if not watch or self.stop_event.is_set():
                    break
                self.statusChanged.emit(
                    f"Capture ended; watching again in {interval}s…"
                )
                if self.stop_event.wait(interval):
                    break
        except _Stop:
            reason = "Stopped."
        except Exception as e:  # noqa: BLE001 - surface to the UI
            if not self.stop_event.is_set():
                self.captureError.emit(str(e) or type(e).__name__)
                return
        finally:
            with contextlib.suppress(Exception):
                self._save(force=True)
            if self._db is not None:
                with contextlib.suppress(Exception):
                    self._db.close()
                self._db = None
        if not self.stop_event.is_set():
            self.captureFinished.emit(reason)


# ---------------------------------------------------------------------------
# Small chart widget (custom-painted, no QtCharts dependency)
# ---------------------------------------------------------------------------


class BarChart(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._series: list[tuple[str, int]] = []
        self.setMinimumHeight(140)

    def set_data(self, series: list[tuple[str, int]]) -> None:
        self._series = list(series)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        painter.fillRect(0, 0, width, height, QColor("#262630"))
        if not self._series:
            painter.setPen(QColor("#8a8a96"))
            painter.drawText(10, 20, "No data yet — start a capture or load a file.")
            painter.end()
            return
        peak = max(v for _label, v in self._series) or 1
        n = len(self._series)
        slot = max(1, (width - 16) // n)
        bar_w = max(2, int(slot * 0.7))
        baseline = height - 24
        painter.setPen(QColor("#3a3a46"))
        painter.drawLine(8, baseline, width - 8, baseline)
        step = max(1, n // 8)
        for i, (label, value) in enumerate(self._series):
            x = 8 + i * slot + (slot - bar_w) // 2
            h = int((value / peak) * (baseline - 18)) if value else 0
            painter.fillRect(x, baseline - h, bar_w, h, QColor("#2f6fed"))
            if i % step == 0:
                painter.setPen(QColor("#8a8a96"))
                short = label[:5] if len(label) > 5 else label
                painter.drawText(x, height - 6, short)
        painter.end()


def _fill_table(table: QTableWidget, headers: list[str], rows: list[list]) -> None:
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.setItem(r, c, QTableWidgetItem(str(value)))
    table.resizeColumnsToContents()


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------


class ChatcapWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Chatcap")
        self.resize(1280, 820)
        self._messages: list[dict] = []
        self._stats = SessionStats()
        self._thread: QThread | None = None
        self._worker: CaptureWorker | None = None
        self._last_stats_count = -1
        self._last_overview_render = 0.0

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # --- capture controls -------------------------------------------
        controls = QGroupBox("Capture")
        form = QFormLayout(controls)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            "https://www.youtube.com/watch?v=VIDEO_ID  (or @handle/live for watch)"
        )
        form.addRow("URL", self.url_edit)

        row = QHBoxLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["auto", "live", "comments"])
        self.mode_combo.setToolTip(
            "auto: detect live/replay/Shorts/regular; comments: scrape all comments + replies"
        )
        row.addWidget(QLabel("Mode"))
        row.addWidget(self.mode_combo)
        self.storage_combo = QComboBox()
        self.storage_combo.addItems(["json", "sqlite"])
        row.addWidget(QLabel("Storage"))
        row.addWidget(self.storage_combo)
        self.append_check = QCheckBox("Append / resume")
        row.addWidget(self.append_check)
        self.fallback_check = QCheckBox("Auto-fallback")
        self.fallback_check.setChecked(True)
        row.addWidget(self.fallback_check)
        self.follow_check = QCheckBox("Follow latest")
        self.follow_check.setChecked(True)
        row.addWidget(self.follow_check)
        form.addRow(row)

        out_row = QHBoxLayout()
        self.output_edit = QLineEdit("my_live_chat.json")
        out_row.addWidget(self.output_edit)
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self._browse_output)
        out_row.addWidget(browse_btn)
        form.addRow("Output", out_row)

        watch_row = QHBoxLayout()
        self.watch_check = QCheckBox("Watch mode (auto-capture when live)")
        watch_row.addWidget(self.watch_check)
        watch_row.addWidget(QLabel("Interval (s)"))
        self.watch_interval = QSpinBox()
        self.watch_interval.setRange(5, 3600)
        self.watch_interval.setValue(60)
        watch_row.addWidget(self.watch_interval)
        form.addRow(watch_row)

        filter_row = QHBoxLayout()
        self.keyword_edit = QLineEdit()
        self.keyword_edit.setPlaceholderText(
            "keyword filter (comma-separated, optional)"
        )
        filter_row.addWidget(QLabel("Keywords"))
        filter_row.addWidget(self.keyword_edit)
        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("user filter (comma-separated, optional)")
        filter_row.addWidget(QLabel("Users"))
        filter_row.addWidget(self.user_edit)
        form.addRow(filter_row)
        root.addWidget(controls)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("▶ Start capture")
        self.start_btn.clicked.connect(self._start_capture)
        btn_row.addWidget(self.start_btn)
        self.stop_btn = QPushButton("■ Stop")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop_capture)
        btn_row.addWidget(self.stop_btn)
        btn_row.addWidget(QLabel("Log search:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("filter displayed messages…")
        self.search_edit.textChanged.connect(self._rerender_log)
        btn_row.addWidget(self.search_edit)
        self.clear_btn = QPushButton("Clear log")
        self.clear_btn.clicked.connect(self._clear_log)
        btn_row.addWidget(self.clear_btn)
        root.addLayout(btn_row)

        export_row = QHBoxLayout()
        export_row.addWidget(QLabel("Export captured:"))
        for fmt in _EXPORT_FORMATS:
            btn = QPushButton(fmt.upper())
            btn.clicked.connect(lambda _checked=False, f=fmt: self._export_now(f))
            export_row.addWidget(btn)
        self.load_btn = QPushButton("Load file… (JSON/SQLite)")
        self.load_btn.clicked.connect(self._load_file)
        export_row.addWidget(self.load_btn)
        root.addLayout(export_row)

        # --- body: log + analytics tabs ---------------------------------
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.log_edit = QTextEdit()
        # Cap retained blocks so a long capture can't grow the document
        # (and its reflow cost) without bound; mirrors the TUI RichLog cap.
        self.log_edit.document().setMaximumBlockCount(5000)
        self.log_edit.setReadOnly(True)
        self.log_edit.setFont(QFont("Consolas", 10))
        splitter.addWidget(self.log_edit)

        tabs = QTabWidget()
        self.summary_label = QLabel("No messages yet.")
        self.summary_label.setWordWrap(True)
        self.sent_bars: dict[str, QProgressBar] = {}
        overview = QVBoxLayout()
        overview.addWidget(self.summary_label)
        for label in ("Positive", "Neutral", "Negative"):
            lbl = QLabel(label)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFormat("%p%")
            self.sent_bars[label] = bar
            overview.addWidget(lbl)
            overview.addWidget(bar)
        self.sent_avg_label = QLabel("")
        overview.addWidget(self.sent_avg_label)
        self.chart = BarChart()
        overview.addWidget(self.chart)
        self.analyze_btn = QPushButton("↻ Refresh analytics")
        self.analyze_btn.clicked.connect(self._refresh_analytics)
        overview.addWidget(self.analyze_btn)
        self.peak_label = QLabel("")
        self.peak_label.setWordWrap(True)
        overview.addWidget(self.peak_label)
        ov_widget = QWidget()
        ov_widget.setLayout(overview)
        tabs.addTab(ov_widget, "Overview")

        self.users_table = QTableWidget()
        self.users_table.setEditTriggers(QTableWidget.NoEditTriggers)
        tabs.addTab(self.users_table, "Top users")

        self.words_table = QTableWidget()
        self.words_table.setEditTriggers(QTableWidget.NoEditTriggers)
        tabs.addTab(self.words_table, "Words & likes")

        self.moments_list = QTextEdit()
        self.moments_list.setReadOnly(True)
        tabs.addTab(self.moments_list, "Notable moments")

        splitter.addWidget(tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self.statusBar().showMessage("Ready.")
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_overview)
        self._timer.start(1000)

    # -- helpers -----------------------------------------------------------

    def _config_inputs_enabled(self, enabled: bool) -> None:
        for w in (
            self.url_edit,
            self.mode_combo,
            self.storage_combo,
            self.output_edit,
            self.append_check,
            self.fallback_check,
            self.watch_check,
            self.watch_interval,
            self.keyword_edit,
            self.user_edit,
        ):
            w.setEnabled(enabled)
        self.start_btn.setEnabled(enabled)
        self.stop_btn.setEnabled(not enabled)

    def _browse_output(self) -> None:
        is_db = self.storage_combo.currentText() == "sqlite"
        caption = "SQLite database" if is_db else "JSON output"
        filt = "SQLite (*.db *.sqlite)" if is_db else "JSON (*.json)"
        default = self.output_edit.text() or (
            "chats.db" if is_db else "my_live_chat.json"
        )
        path, _ = QFileDialog.getSaveFileName(self, caption, default, filt)
        if path:
            self.output_edit.setText(path)

    def _matches_search(self, msg: dict) -> bool:
        needle = self.search_edit.text().strip().lower()
        if not needle:
            return True
        haystack = (
            f"{msg.get('user_display_name') or ''} {message_text(msg)} "
            f"{msg.get('timestamp') or ''}"
        ).lower()
        return needle in haystack

    def _append_to_log(self, msg: dict) -> None:
        if not self._matches_search(msg):
            return
        self.log_edit.append(format_message_html(msg))
        if self.follow_check.isChecked():
            bar = self.log_edit.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _rerender_log(self) -> None:
        matched = [m for m in self._messages if self._matches_search(m)]
        shown = matched[-5000:]
        self.log_edit.setHtml(
            "".join(f"<div>{format_message_html(m)}</div>" for m in shown)
        )
        if self.follow_check.isChecked():
            bar = self.log_edit.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _clear_log(self) -> None:
        self.log_edit.clear()

    # -- capture lifecycle -------------------------------------------------

    def _start_capture(self) -> None:
        url = self.url_edit.text().strip()
        output = self.output_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "Chatcap", "Enter a YouTube URL first.")
            self.url_edit.setFocus()
            return
        if not output:
            QMessageBox.warning(self, "Chatcap", "Choose an output path first.")
            return
        mode = self.mode_combo.currentText()
        storage = "db" if self.storage_combo.currentText() == "sqlite" else "json"
        if output and storage == "json" and not output.lower().endswith(".json"):
            output += ".json"
            self.output_edit.setText(output)
        if storage == "db" and output.lower().endswith(".json"):
            QMessageBox.warning(
                self, "Chatcap", "SQLite storage needs a .db/.sqlite path, not .json."
            )
            return

        self._messages = []
        self._stats.reset()
        self._last_stats_count = -1
        self.log_edit.clear()
        self._refresh_overview(force=True)

        config = {
            "url": url,
            "mode": mode,
            "auto_fallback": self.fallback_check.isChecked(),
            "append": self.append_check.isChecked(),
            "storage": storage,
            "output_path": output,
            "keywords": parse_csv_values(self.keyword_edit.text()),
            "users": parse_csv_values(self.user_edit.text()),
            "watch": self.watch_check.isChecked(),
            "watch_interval": self.watch_interval.value(),
        }
        self._worker = CaptureWorker(config)
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.messageReceived.connect(self._on_message)
        self._worker.existingLoaded.connect(self._on_existing)
        self._worker.statusChanged.connect(self._on_status)
        self._worker.captureFinished.connect(self._on_finished)
        self._worker.captureError.connect(self._on_error)
        self._thread.start()
        self._config_inputs_enabled(False)
        self.statusBar().showMessage(f"▶ Capturing · saving → {output}")

    def _stop_capture(self) -> None:
        if self._worker is not None:
            self._worker.request_stop()
        self.statusBar().showMessage("⏹ Stopping… (data is saved first)")
        self.stop_btn.setEnabled(False)

    def _cleanup_thread(self) -> None:
        if self._thread is not None:
            self._thread.quit()
            self._thread = None
        self._worker = None
        self._config_inputs_enabled(True)

    def _on_message(self, msg: dict) -> None:
        self._messages.append(msg)
        self._stats.add(msg)
        self._append_to_log(msg)
        now = time.monotonic()
        if now - self._last_overview_render > 0.5:
            self._last_overview_render = now
            self._refresh_overview(force=True)

    def _on_existing(self, messages: list) -> None:
        for msg in messages:
            self._messages.append(msg)
            self._stats.add(msg)
            self._append_to_log(msg)
        self.statusBar().showMessage(
            f"Resumed: {len(messages)} existing messages loaded."
        )

    def _on_status(self, text: str) -> None:
        self.statusBar().showMessage(text)

    def _on_finished(self, reason: str) -> None:
        extra = f" {reason}" if reason else ""
        self.statusBar().showMessage(
            f"✅ Done.{extra} {len(self._messages)} messages → "
            f"{self.output_edit.text().strip()}"
        )
        self._refresh_overview(force=True)
        self._refresh_analytics()
        self._cleanup_thread()

    def _on_error(self, text: str) -> None:
        self.statusBar().showMessage(f"❌ Error: {text}")
        self.log_edit.append(
            f'<span style="color:#ff6666;font-weight:bold">ERROR: {html.escape(text)}</span>'
        )
        self._cleanup_thread()

    # -- stats / analytics ---------------------------------------------------

    def _refresh_overview(self, force: bool = False) -> None:
        if not force and len(self._messages) == self._last_stats_count:
            return
        self._last_stats_count = len(self._messages)
        s = self._stats
        text = (
            f"Messages: <b>{s.count}</b> · Users: <b>{len(s.users)}</b> · "
            f"Likes: <b>{s.likes}</b> · Super Chats: <b>{s.super_chats}</b> · "
            f"Memberships: <b>{s.memberships}</b> · Replies: <b>{s.replies}</b>"
        )
        self.summary_label.setText(text)
        sent = s.sentiment_summary()
        peak = max(sent["positive"], sent["neutral"], sent["negative"], 1)
        self.sent_bars["Positive"].setValue(round(100 * sent["positive"] / peak))
        self.sent_bars["Neutral"].setValue(round(100 * sent["neutral"] / peak))
        self.sent_bars["Negative"].setValue(round(100 * sent["negative"] / peak))
        self.sent_avg_label.setText(
            f"Sentiment — 😄 {sent['positive']} · 😐 {sent['neutral']} · "
            f"😞 {sent['negative']} · Avg score {sent['avg_compound']:+.2f}"
            if sent["total"]
            else "Sentiment: no scored messages yet."
        )
        self.chart.set_data(s.timeline_series(60))

    def _refresh_analytics(self) -> None:
        if not self._messages:
            _fill_table(self.users_table, ["User", "Messages", "Share %"], [])
            _fill_table(self.words_table, ["Word", "Count"], [])
            self.moments_list.setPlainText("No messages to analyze yet.")
            self.peak_label.setText("")
            return
        from .analytics import analyze_messages

        has_likes = any("like_count" in m for m in self._messages)
        analysis = analyze_messages(self._messages, top=20, has_likes=has_likes)

        _fill_table(
            self.users_table,
            ["#", "User", "Handle", "Messages", "Share %", "Likes"],
            [
                [
                    u.get("rank"),
                    u.get("user"),
                    u.get("handle"),
                    u.get("messages"),
                    u.get("share_pct"),
                    "",
                ]
                for u in analysis.most_active_users
            ],
        )
        # Likes per user come from participation ranking when available.
        likes_by_user = {
            r.get("user"): r.get("likes_received")
            for r in analysis.participation_ranking
        }
        for row in range(self.users_table.rowCount()):
            name_item = self.users_table.item(row, 1)
            if name_item and name_item.text() in likes_by_user:
                self.users_table.setItem(
                    row, 5, QTableWidgetItem(str(likes_by_user[name_item.text()]))
                )

        word_rows = [
            [w.get("word"), w.get("count")] for w in analysis.most_repeated_words
        ]
        if analysis.most_liked:
            like_rows = [
                [
                    f"❤ {m.get('like_count')} · {m.get('user')} [{m.get('timestamp')}]: "
                    f"{str(m.get('text') or '')[:80]}",
                    m.get("like_count"),
                ]
                for m in analysis.most_liked[:10]
            ]
            _fill_table(
                self.words_table,
                ["Word / most liked", "Count"],
                word_rows + [["— most liked —", ""]] + like_rows,
            )
        else:
            _fill_table(self.words_table, ["Word", "Count"], word_rows)

        if analysis.peak_activity.get("busiest_count"):
            pa = analysis.peak_activity
            self.peak_label.setText(
                f"Peak: {pa.get('busiest_count')} msgs in bucket "
                f"{pa.get('busiest_bucket')} ({pa.get('busiest_start')})"
            )
        else:
            self.peak_label.setText(analysis.peak_activity.get("note", ""))

        if analysis.notable_moments:
            lines = []
            for moment in analysis.notable_moments:
                lines.append(
                    f"◆ {moment.get('start_label')}–{moment.get('end_label')} "
                    f"({moment.get('message_count')} msgs, "
                    f"z={moment.get('z_score')}, "
                    f"{', '.join(moment.get('triggers') or [])}) "
                    f"[?t={moment.get('youtube_t')}]"
                )
                for tm in moment.get("top_messages") or []:
                    lines.append(
                        f"    [{tm.get('timestamp')}] {tm.get('user')}: {tm.get('text')}"
                    )
            self.moments_list.setPlainText("\n".join(lines))
        else:
            self.moments_list.setPlainText(
                analysis.moments_note or "No notable moments detected."
            )

    # -- export / load -------------------------------------------------------

    def _export_now(self, fmt: str) -> None:
        if not self._messages:
            QMessageBox.information(
                self, "Export", "Nothing to export yet — capture or load a file first."
            )
            return
        default_name = f"chatcap-export.{fmt}"
        filt = {
            "json": "JSON (*.json)",
            "csv": "CSV (*.csv)",
            "md": "Markdown (*.md)",
            "html": "HTML (*.html)",
        }[fmt]
        path, _ = QFileDialog.getSaveFileName(
            self, f"Export {fmt.upper()}", default_name, filt
        )
        if not path:
            return
        if not path.lower().endswith(f".{fmt}"):
            path += f".{fmt}"
        try:
            export_messages(list(self._messages), path, fmt)
        except Exception as e:  # noqa: BLE001 - surface to the user
            QMessageBox.critical(self, "Export failed", str(e))
            return
        self.statusBar().showMessage(
            f"Exported {len(self._messages)} messages → {path}", 8000
        )

    def _load_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load captured file",
            "",
            "Chatcap captures (*.json *.db *.sqlite);;All files (*)",
        )
        if not path:
            return
        try:
            if path.lower().endswith((".db", ".sqlite")):
                with ChatDatabase(path, create=False) as db:
                    messages = db.load_messages()
            else:
                data = json.loads(Path(path).read_text(encoding="utf-8"))
                if not isinstance(data, list):
                    raise ValueError("input must be a JSON array")
                messages = [m for m in data if isinstance(m, dict)]
        except Exception as e:  # noqa: BLE001 - surface to the user
            QMessageBox.critical(self, "Load failed", str(e))
            return
        self._messages = list(messages)
        self._stats.reset()
        for msg in self._messages:
            self._stats.add(msg)
        self._last_stats_count = -1
        self._rerender_log()
        self._refresh_overview(force=True)
        self._refresh_analytics()
        self.statusBar().showMessage(
            f"Loaded {len(self._messages)} messages from {path}", 8000
        )

    # -- window lifecycle ----------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self._worker is not None:
            self._worker.request_stop()
            if self._thread is not None:
                self._thread.wait(5000)
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    _require_qt()
    app = QApplication(sys.argv[:1] + list(argv or []))
    app.setStyle("Fusion")
    app.setStyleSheet(DARK_QSS)
    window = ChatcapWindow()
    window.show()
    return app.exec() if hasattr(app, "exec") else app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
