"""Tests for YouTube Shorts URL detection."""

from __future__ import annotations

import pytest

from chatcap.utils import extract_video_id, is_shorts_url


class TestShortsDetection:
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.youtube.com/shorts/abc123XYZ",
            "https://m.youtube.com/shorts/abc123XYZ",
            "https://youtube.com/shorts/abc123XYZ?feature=share",
            "https://youtu.be/shorts/abc123XYZ",
        ],
    )
    def test_is_shorts_url_true(self, url):
        assert is_shorts_url(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.youtube.com/watch?v=abc123XYZ",
            "https://youtu.be/abc123XYZ",
            "https://www.youtube.com/embed/abc123XYZ",
            "https://www.youtube.com/live/abc123XYZ",
            "",
            "abc123XYZ",
        ],
    )
    def test_is_shorts_url_false(self, url):
        assert is_shorts_url(url) is False

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://www.youtube.com/shorts/abc123XYZ", "abc123XYZ"),
            ("https://m.youtube.com/shorts/abc123XYZ", "abc123XYZ"),
            ("https://www.youtube.com/watch?v=abc123XYZ", "abc123XYZ"),
            ("https://youtu.be/abc123XYZ", "abc123XYZ"),
            ("https://www.youtube.com/live/abc123XYZ", "abc123XYZ"),
            ("abc123XYZ", "abc123XYZ"),
        ],
    )
    def test_extract_video_id(self, url, expected):
        assert extract_video_id(url) == expected
