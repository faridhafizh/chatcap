"""CommentScraper fallback: yt-dlp HTTP 403 -> native Innertube rescue.

Regression context: ``ERROR: Unable to download API page: HTTP Error 403``
is yt-dlp's Innertube call being rejected by YouTube. It surfaced in
``_run_ytdlp`` as a bare ``RuntimeError`` with no retry/rescue and (for
Shorts) the native-scrape hint was dropped on the error path.
"""

from __future__ import annotations

import threading

import pytest

from chatcap.comments import CommentScraper, _ytdlp_error_hint

REGULAR_URL = "https://www.youtube.com/watch?v=vid12345678"
SHORTS_URL = "https://www.youtube.com/shorts/vid12345678"
YTDLP_403 = "ERROR: Unable to download API page: HTTP Error 403: Forbidden"


class _FakeNative:
    """Stand-in for InnertubeCommentScraper (patched into its module)."""

    mode = "ok"  # "ok" | "fail" | "empty"
    instances: list = []

    def __init__(self, url, stop, downloader=None):
        self.url = url
        self.n_top = 0
        self.n_reply = 0
        self.finished_reason = ""
        _FakeNative.instances.append(self)

    _IDS = {
        "ok": ["n1", "n2"],
        "overlap": ["n2", "n3", "n4"],  # n2 duplicates the yt-dlp partial
        "duponly": ["n1", "n2"],
    }

    def run(self, emit):
        if _FakeNative.mode == "fail":
            raise RuntimeError("HTTP Error 403: Forbidden (native)")
        if _FakeNative.mode == "empty":
            self.finished_reason = "No comments found — they may be disabled."
            return
        for mid in _FakeNative._IDS[_FakeNative.mode]:
            self.n_top += 1
            emit(
                {
                    "message_id": mid,
                    "comment": f"native comment {mid}",
                    "message_type": "comment",
                }
            )
        self.finished_reason = f"{self.n_top} comments + 0 replies."


class _FakeYDL:
    """Stand-in yt_dlp.YoutubeDL whose extract_info raises (or not)."""

    mode = "fail403"  # "fail403" | "ok"

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        if _FakeYDL.mode == "fail403":
            raise RuntimeError(YTDLP_403)
        return {"comments": []}


@pytest.fixture
def fake_ytdlp(monkeypatch):
    _FakeYDL.mode = "fail403"
    monkeypatch.setattr("yt_dlp.YoutubeDL", _FakeYDL)
    return _FakeYDL


@pytest.fixture
def fake_native(monkeypatch):
    _FakeNative.mode = "ok"
    _FakeNative.instances = []
    monkeypatch.setattr(
        "chatcap.innertube_comments.InnertubeCommentScraper", _FakeNative
    )
    return _FakeNative


class TestYtdlpErrorHint:
    def test_403_hint_is_actionable(self):
        hint = _ytdlp_error_hint(
            "Unable to download API page: HTTP Error 403: Forbidden"
        )
        assert "403" in hint
        assert "pip install -U yt-dlp" in hint

    def test_other_errors_have_no_hint(self):
        assert _ytdlp_error_hint("Video unavailable") == ""


class TestRegularRescue:
    def test_native_rescue_after_ytdlp_403(self, fake_ytdlp, fake_native):
        scraper = CommentScraper(REGULAR_URL, threading.Event())
        out: list[dict] = []
        scraper.run(out.append)  # must not raise
        assert [m["message_id"] for m in out] == ["n1", "n2"]
        assert scraper.finished_reason == "2 comments + 0 replies."
        assert len(fake_native.instances) == 1

    def test_both_fail_reports_both_causes(self, fake_ytdlp, fake_native):
        fake_native.mode = "fail"
        scraper = CommentScraper(REGULAR_URL, threading.Event())
        with pytest.raises(RuntimeError) as excinfo:
            scraper.run(lambda m: None)
        message = str(excinfo.value)
        assert "HTTP Error 403" in message  # yt-dlp cause
        assert "pip install -U yt-dlp" in message  # actionable hint
        assert "native scrape also failed" in message  # native cause kept

    def test_native_not_tried_when_ytdlp_works(self, fake_ytdlp, fake_native):
        fake_ytdlp.mode = "ok"
        scraper = CommentScraper(REGULAR_URL, threading.Event())
        scraper.run(lambda m: None)
        assert fake_native.instances == []


def _fake_partial_ytdlp(self, emit):
    """yt-dlp delivers n1+n2, then dies mid-pagination with a 403."""
    self._ytdlp_seen_ids = {"n1", "n2"}
    for mid in ("n1", "n2"):
        self.n_top += 1
        emit(
            {
                "message_id": mid,
                "comment": f"ytdlp comment {mid}",
                "message_type": "comment",
            }
        )
    return "Unable to download API page: HTTP Error 403: Forbidden"


class TestPartialRescue:
    """Screenshot case: yt-dlp dies after ~135 comments — complete them."""

    def test_native_completes_partial_without_duplicates(
        self, fake_native, monkeypatch
    ):
        fake_native.mode = "overlap"
        monkeypatch.setattr(CommentScraper, "_run_ytdlp", _fake_partial_ytdlp)
        scraper = CommentScraper(REGULAR_URL, threading.Event())
        out: list[dict] = []
        scraper.run(out.append)
        assert [m["message_id"] for m in out] == ["n1", "n2", "n3", "n4"]
        assert scraper.n_top == 4  # duplicate n2 not counted twice
        assert "native rescue completed" in scraper.finished_reason

    def test_partial_kept_when_native_adds_nothing(self, fake_native, monkeypatch):
        fake_native.mode = "duponly"
        monkeypatch.setattr(CommentScraper, "_run_ytdlp", _fake_partial_ytdlp)
        scraper = CommentScraper(REGULAR_URL, threading.Event())
        out: list[dict] = []
        scraper.run(out.append)  # partial data retained, no exception
        assert [m["message_id"] for m in out] == ["n1", "n2"]
        assert scraper.finished_reason.startswith("Stopped early")


class TestShortsHintPreserved:
    def test_native_hint_survives_ytdlp_error(self, fake_ytdlp, fake_native):
        fake_native.mode = "fail"
        scraper = CommentScraper(SHORTS_URL, threading.Event())
        with pytest.raises(RuntimeError) as excinfo:
            scraper.run(lambda m: None)
        message = str(excinfo.value)
        assert "HTTP Error 403" in message
        assert "native Shorts scrape failed" in message

    def test_shorts_native_success_skips_ytdlp(self, fake_ytdlp, fake_native):
        scraper = CommentScraper(SHORTS_URL, threading.Event())
        out: list[dict] = []
        scraper.run(out.append)
        assert len(out) == 2
        assert scraper.finished_reason == "2 comments + 0 replies."
