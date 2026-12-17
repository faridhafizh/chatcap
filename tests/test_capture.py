"""Tests for chatcap.capture.run_capture fallback orchestration."""

from __future__ import annotations

import threading

import pytest

from chatcap.capture import run_capture
from chatcap.streaming import NoLiveChatError
from chatcap.video_mode import VideoDetection

URL = "https://www.youtube.com/watch?v=vid12345678"
SHORTS_URL = "https://www.youtube.com/shorts/vid12345678"


def _msg(mid):
    return {
        "message_id": mid,
        "user_display_name": "Alice",
        "comment": "hi",
        "message_type": "text",
    }


class FakeStreamer:
    def __init__(self, messages, finished_reason="End of replay.", error=None):
        self._messages = messages
        self.finished_reason = finished_reason
        self._error = error
        self.state = {}

    def messages(self):
        if self._error is not None:
            raise self._error
        yield from self._messages


class FakeScraper:
    def __init__(self, messages, finished_reason="2 comments + 0 replies.", error=None):
        self._messages = messages
        self.finished_reason = finished_reason
        self._error = error

    def run(self, emit):
        if self._error is not None:
            raise self._error
        for m in self._messages:
            emit(m)


def _factories(streamer=None, scraper=None):
    def streamer_factory(url, stop, *, resume_state=None, on_state=None):
        return streamer

    def scraper_factory(url, stop):
        return scraper

    return streamer_factory, scraper_factory


def _detect(**kw):
    def detect(url):
        return VideoDetection(url=url, video_id="vid12345678", **kw)

    return detect


class TestRunCapture:
    def test_live_happy_path(self):
        streamer = FakeStreamer([_msg("m1")])
        sf, cf = _factories(streamer=streamer)
        out = []
        result = run_capture(
            URL,
            threading.Event(),
            out.append,
            mode="live",
            streamer_factory=sf,
            scraper_factory=cf,
        )
        assert result.mode_used == "live" and not result.fell_back
        assert [m["message_id"] for m in out] == ["m1"]

    def test_live_no_chat_falls_back_to_comments(self):
        streamer = FakeStreamer([], error=NoLiveChatError("no chat"))
        scraper = FakeScraper([_msg("c1")])
        sf, cf = _factories(streamer, scraper)
        out, fallbacks = [], []
        result = run_capture(
            URL,
            threading.Event(),
            out.append,
            mode="live",
            streamer_factory=sf,
            scraper_factory=cf,
            on_fallback=lambda t, m: fallbacks.append((t, m)),
        )
        assert result.fell_back and result.mode_used == "comments"
        assert fallbacks and fallbacks[0][1] == "comments"
        assert [m["message_id"] for m in out] == ["c1"]

    def test_no_fallback_reraises(self):
        streamer = FakeStreamer([], error=NoLiveChatError("no chat"))
        sf, cf = _factories(streamer=streamer)
        with pytest.raises(NoLiveChatError):
            run_capture(
                URL,
                threading.Event(),
                lambda m: None,
                mode="live",
                auto_fallback=False,
                streamer_factory=sf,
                scraper_factory=cf,
            )

    def test_no_fallback_after_messages_emitted(self):
        # A failure mid-stream must not silently switch sources.
        def gen():
            yield _msg("m1")
            raise NoLiveChatError("no chat")

        streamer = FakeStreamer([])
        streamer.messages = gen
        sf, cf = _factories(streamer=streamer, scraper=FakeScraper([_msg("c1")]))
        out = []
        with pytest.raises(NoLiveChatError):
            run_capture(
                URL,
                threading.Event(),
                out.append,
                mode="live",
                streamer_factory=sf,
                scraper_factory=cf,
            )
        assert [m["message_id"] for m in out] == ["m1"]

    def test_auto_shorts_goes_straight_to_comments(self):
        scraper = FakeScraper([_msg("c1")])
        streamer = FakeStreamer([_msg("must-not-run")])
        sf, cf = _factories(streamer, scraper)
        out = []
        result = run_capture(
            SHORTS_URL,
            threading.Event(),
            out.append,
            mode="auto",
            streamer_factory=sf,
            scraper_factory=cf,
            detect_fn=_detect(is_shorts=True),
        )
        assert result.mode_used == "comments" and not result.fell_back
        assert out[0]["message_id"] == "c1"

    def test_comments_empty_with_chat_falls_back_to_live(self):
        # Explicit comments on a video that detection confirms has chat:
        # an empty scrape hops to live chat.
        scraper = FakeScraper(
            [], finished_reason="No comments found — they may be disabled."
        )
        streamer = FakeStreamer([_msg("m1")], finished_reason="live ended")
        sf, cf = _factories(streamer, scraper)
        out = []
        result = run_capture(
            URL,
            threading.Event(),
            out.append,
            mode="comments",
            streamer_factory=sf,
            scraper_factory=cf,
            detect_fn=_detect(has_live_chat=True, has_comments=False),
        )
        assert result.fell_back and result.mode_used == "live"
        assert [m["message_id"] for m in out] == ["m1"]

    def test_comments_empty_without_chat_stays_comments(self):
        scraper = FakeScraper(
            [], finished_reason="No comments found — they may be disabled."
        )
        sf, cf = _factories(streamer=FakeStreamer([_msg("m1")]), scraper=scraper)
        result = run_capture(
            URL,
            threading.Event(),
            lambda m: None,
            mode="comments",
            streamer_factory=sf,
            scraper_factory=cf,
            detect_fn=_detect(has_live_chat=False),
        )
        assert not result.fell_back and result.mode_used == "comments"
        assert result.finished_reason.startswith("No comments found")

    def test_comments_error_falls_back_when_chat_seen(self):
        scraper = FakeScraper([], error=RuntimeError("yt-dlp blew up"))
        streamer = FakeStreamer([_msg("m1")])
        sf, cf = _factories(streamer, scraper)
        out = []
        result = run_capture(
            URL,
            threading.Event(),
            out.append,
            mode="comments",
            streamer_factory=sf,
            scraper_factory=cf,
            detect_fn=_detect(has_live_chat=True),
        )
        assert result.fell_back and result.mode_used == "live"
        assert [m["message_id"] for m in out] == ["m1"]
