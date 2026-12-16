"""Tests for watch mode URL resolution."""

from __future__ import annotations

from chatcap.watch import resolve_live_status


class _FakeDownloader:
    def __init__(self, pages: dict[str, str]):
        self.pages = pages

    def extract_video_id(self, url: str) -> str:
        # Minimal behavior matching the real downloader's fallback.
        for marker in ("watch?v=", "youtu.be/", "/embed/", "/v/"):
            if marker in url:
                return url.split(marker, 1)[1].split("&")[0].split("?")[0]
        if len(url) == 11:
            return url
        return url

    def fetch_html(self, url: str) -> str:
        if url not in self.pages:
            raise AssertionError(f"unexpected fetch: {url}")
        return self.pages[url]


class TestResolveLiveStatus:
    def test_video_url_live(self):
        url = "https://www.youtube.com/watch?v=abc123def45"
        dl = _FakeDownloader(
            {
                url: '<html><meta name="title" content="Live!"><script>{"isLive":true}</script></html>'
            }
        )
        st = resolve_live_status(url, downloader=dl)
        assert st.video_id == "abc123def45"
        assert st.is_live is True
        assert st.title == "Live!"

    def test_video_url_not_live(self):
        url = "https://www.youtube.com/watch?v=abc123def45"
        dl = _FakeDownloader({url: '<html><script>{"isLive":false}</script></html>'})
        st = resolve_live_status(url, downloader=dl)
        assert st.video_id == "abc123def45"
        assert st.is_live is False

    def test_channel_live_url_resolves_live_video(self):
        channel_live = "https://www.youtube.com/@example/live"
        watch = "https://www.youtube.com/watch?v=abc123def45"
        dl = _FakeDownloader(
            {
                channel_live: (
                    '<html><link rel="canonical" href="https://www.youtube.com/watch?v=abc123def45">'
                    '<script>var x = {"isLiveNow":true};</script></html>'
                ),
                watch: '<html><script>{"isLive":true}</script></html>',
            }
        )
        st = resolve_live_status(channel_live, downloader=dl)
        assert st.video_id == "abc123def45"
        assert st.is_live is True
        assert st.source_url == watch

    def test_channel_live_url_not_live(self):
        channel_live = "https://www.youtube.com/@example/live"
        dl = _FakeDownloader(
            {
                channel_live: "<html><title>Example Channel</title></html>",
            }
        )
        st = resolve_live_status(channel_live, downloader=dl)
        assert st.video_id is None
        assert st.is_live is False
