"""Pilot tests for the redesigned TUI (sidebar, export menu, batch strip)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chatcap.app import ChatcapApp, HelpScreen
from chatcap.capture import CaptureResult

MESSAGES = [
    {
        "message_id": "c1",
        "user_id": "UC1",
        "user_display_name": "Alice",
        "comment": "nice short",
        "message_type": "comment",
        "like_count": 42,
        "is_reply": False,
    },
    {
        "message_id": "r1",
        "user_id": "UC2",
        "user_display_name": "Bob",
        "comment": "a reply",
        "message_type": "comment",
        "like_count": 0,
        "is_reply": True,
        "parent_id": "c1",
    },
]


def _fake_run_capture(url, stop, emit, **kwargs):
    for m in MESSAGES:
        emit(dict(m))
    mode_used = kwargs.get("mode")
    return CaptureResult(
        mode_used="comments" if mode_used in (None, "auto") else mode_used,
        finished_reason="2 comments + 0 replies.",
    )


class _TuiCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp_path = Path(self._tmpdir.name)
        patcher = patch("chatcap.app.run_capture", side_effect=_fake_run_capture)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestChatcapAppTui(_TuiCase):
    async def test_sidebar_stats_and_auto_badge(self):
        app = ChatcapApp(
            "https://www.youtube.com/shorts/vid12345678",
            output_file=str(self.tmp_path / "out.json"),
            mode="auto",
        )
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            info = str(app.query_one("#video-info").render())
            self.assertIn("vid12345678", info)
            self.assertIn("AUTO", info)
            self.assertIn("42", str(app.query_one("#stats").render()))
            self.assertIn("████", str(app.query_one("#chart").render()))
            self.assertIn("[AUTO", str(app.query_one("#status").render()))
            # Offline sentiment block: "nice short" -> POS, "a reply" -> NEU.
            sentiment = str(app.query_one("#sentiment").render())
            self.assertIn("Positive", sentiment)
            self.assertIn("Negative", sentiment)
            self.assertIn("Neutral", sentiment)
            self.assertIn("Avg score", sentiment)
            self.assertEqual(app._stat_sent_pos, 1)
            self.assertEqual(app._stat_sent_neu, 1)
            self.assertEqual(app.saved[0]["_sentiment"]["label"], "POSITIVE")

    async def test_export_menu_exports_csv(self):
        out = self.tmp_path / "out.json"
        app = ChatcapApp(
            "https://www.youtube.com/shorts/vid12345678",
            output_file=str(out),
            mode="auto",
        )
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await pilot.press("e")
            self.assertIn("visible", app.query_one("#export-menu").classes)
            await pilot.click("#export-csv")
            await pilot.pause()
            exported = self.tmp_path / "out-export.csv"
            self.assertTrue(exported.exists())
            self.assertIn("nice short", exported.read_text(encoding="utf-8-sig"))

    async def test_export_buttons_have_visible_labels(self):
        # Regression: forcing Button height:1 clipped labels (content
        # height 0) — menu opened but button text was invisible.
        app = ChatcapApp(
            "https://www.youtube.com/shorts/vid12345678",
            output_file=str(self.tmp_path / "out.json"),
            mode="auto",
        )
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await pilot.press("e")
            await pilot.pause()
            screenshot = app.export_screenshot()
            for fmt in ("json", "csv", "md", "html"):
                button = app.query_one(f"#export-{fmt}")
                self.assertGreater(
                    button.size.height,
                    0,
                    f"export-{fmt} button has no visible label area",
                )
                self.assertIn(fmt.upper(), screenshot)

    async def test_theme_sidebar_and_help_keys(self):
        app = ChatcapApp(
            "https://www.youtube.com/watch?v=vid12345678",
            output_file=str(self.tmp_path / "out.json"),
        )
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            before = app.theme
            await pilot.press("t")
            self.assertNotEqual(app.theme, before)
            await pilot.press("h")
            self.assertFalse(app.query_one("#sidebar").display)
            await pilot.press("h")
            self.assertTrue(app.query_one("#sidebar").display)
            await pilot.press("?")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.press("escape")
            await pilot.pause()
            self.assertNotIsInstance(app.screen, HelpScreen)

    async def test_narrow_terminal_hides_sidebar(self):
        app = ChatcapApp(
            "https://www.youtube.com/watch?v=vid12345678",
            output_file=str(self.tmp_path / "out.json"),
        )
        async with app.run_test(size=(70, 30)) as pilot:
            await pilot.pause()
            self.assertFalse(app.query_one("#sidebar").display)


class _StubProcessor:
    mode = "auto"
    max_workers = 1
    _count = 0
    _errors: list = []

    def __init__(self, urls):
        self._url_status = {
            u: {"video_id": "vid12345678", "status": "pending", "count": 0}
            for u in urls
        }
        import threading

        self._stop = threading.Event()

    def _worker(self, url):
        return url, None

    def _save(self, force=False):
        pass


class TestBatchStrip(_TuiCase):
    async def test_horizontal_strip_pills_update(self):
        from chatcap.batch_app import BatchApp

        url = "https://www.youtube.com/watch?v=vid12345678"
        processor = _StubProcessor([url])
        app = BatchApp(
            processor=processor,
            urls=[url],
            comment_mode=False,
            output_file="batch.json",
        )
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            pill = app.query_one("#strip-vid12345678")
            self.assertIn("vid12345678", str(pill.render()))
            processor._url_status[url]["count"] = 7
            app._update_url_status(url, "running")
            self.assertIn("7", str(pill.render()))
            self.assertIn("running", pill.classes)
