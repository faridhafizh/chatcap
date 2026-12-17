"""Tests for chatcap.video_mode - kind classification + mode choice."""

from __future__ import annotations

import pytest

from chatcap.video_mode import (
    VideoDetection,
    choose_mode,
    classify_html,
    find_chat_continuation,
    find_comment_continuation,
    normalize_mode,
)

WATCH = "https://www.youtube.com/watch?v=abc123XYZ"
SHORTS = "https://www.youtube.com/shorts/abc123XYZ"


class TestClassifyHtml:
    def test_live_now(self):
        det = classify_html('"isLiveNow":true,"isLive":true', WATCH)
        assert det.is_live_now and det.is_live
        assert det.kind == "live"
        assert det.recommended_mode == "live"

    def test_ended_live_is_replay(self):
        det = classify_html('"isLive":true', WATCH)
        assert det.is_live and not det.is_live_now
        assert det.kind == "replay"
        assert det.recommended_mode == "live"

    def test_upcoming_premiere(self):
        det = classify_html(
            '"isUpcoming":true,"scheduledStartTimestamp":"2027-01-01T00:00:00Z"', WATCH
        )
        assert det.is_upcoming_premiere
        assert det.kind == "upcoming_premiere"

    def test_shorts_url(self):
        det = classify_html("", SHORTS)
        assert det.is_shorts
        assert det.kind == "shorts"
        assert det.recommended_mode == "comments"

    def test_live_shorts_prefers_live(self):
        det = classify_html('"isLiveNow":true', SHORTS)
        assert det.kind == "live"
        assert det.recommended_mode == "live"

    def test_regular_video_without_chat_recommends_comments(self):
        det = VideoDetection(url=WATCH, has_live_chat=False, has_comments=True)
        assert det.kind == "regular"
        assert det.recommended_mode == "comments"

    def test_unknown_when_nothing_seen(self):
        det = classify_html("", WATCH)
        assert det.kind == "unknown"
        assert det.recommended_mode == "live"  # historical default


class TestContinuationSearch:
    INITIAL = {
        "contents": {
            "commentSectionRenderer": {
                "contents": [
                    {
                        "continuationItemRenderer": {
                            "continuationEndpoint": {
                                "continuationCommand": {"token": "comment-tok"}
                            }
                        }
                    }
                ]
            },
            "liveChatContinuation": {
                "continuationItemRenderer": {
                    "continuationCommand": {"token": "chat-tok"}
                }
            },
        }
    }

    def test_find_chat(self):
        assert find_chat_continuation(self.INITIAL) == "chat-tok"

    def test_find_comments(self):
        assert find_comment_continuation(self.INITIAL) == "comment-tok"

    def test_missing_returns_empty(self):
        assert find_chat_continuation({}) == ""
        assert find_comment_continuation(None) == ""


class TestChooseMode:
    @pytest.mark.parametrize(
        "preferred,comment_mode,expected",
        [
            (None, True, "comments"),
            (None, False, "live"),  # auto + unknown -> live (historical)
            ("auto", False, "live"),
            ("live", False, "live"),
            ("comments", False, "comments"),
            ("comment", False, "comments"),
        ],
    )
    def test_table(self, preferred, comment_mode, expected):
        det = VideoDetection(url=WATCH)
        assert choose_mode(preferred, det, comment_mode=comment_mode) == expected

    def test_auto_shorts_chooses_comments(self):
        det = VideoDetection(url=SHORTS, is_shorts=True)
        assert choose_mode("auto", det) == "comments"

    def test_mode_wins_over_detection(self):
        det = VideoDetection(url=SHORTS, is_shorts=True)
        assert choose_mode("live", det) == "live"

    def test_normalize_rejects_unknown(self):
        with pytest.raises(ValueError):
            normalize_mode("banana")
