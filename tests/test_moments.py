"""Tests for notable-moment detection."""

from __future__ import annotations

from chatcap.analytics import analyze_messages
from chatcap.analytics.moments import detect_moments


def _msg(offset_ms, text="hello", mtype="text", uid="UC1", name="Alice", mid=None):
    return {
        "user_id": uid,
        "user_display_name": name,
        "user_handle": f"@{name}",
        "datetime": "2026-11-02T14:00:00",
        "timestamp": "0:00:00",
        "comment": text,
        "message_type": mtype,
        "message_id": mid or f"m-{offset_ms}-{text}-{name}",
        "video_offset_ms": str(offset_ms),
    }


class TestDetectMoments:
    def test_detects_spike_window(self):
        msgs = []
        # Quiet baseline: 1 msg per 30s bucket for 10 buckets.
        for i in range(10):
            msgs.append(_msg(i * 30_000 + 100, text="normal msg", mid=f"base-{i}"))
        # Spike at bucket starting 300_000ms (10th bucket): 20 messages.
        for j in range(20):
            msgs.append(
                _msg(
                    300_000 + j * 100,
                    text="wow insane clutch",
                    uid=f"UC{j}",
                    name=f"User{j}",
                    mid=f"spike-{j}",
                )
            )

        moments = detect_moments(msgs, bucket_seconds=30, min_messages=5)
        assert moments
        top = moments[0]
        assert top["start_offset_ms"] == 300_000
        assert top["message_count"] >= 20
        assert "spike" in top["triggers"]
        assert top["youtube_t"] == "5m0s"
        assert top["top_messages"]

    def test_detects_superchat_burst(self):
        msgs = []
        for i in range(10):
            msgs.append(_msg(i * 30_000 + 100, text="normal", mid=f"base-{i}"))
        # Two super chats in same window (not enough for volume spike alone).
        msgs.append(_msg(300_100, text="big play", mtype="super_chat", mid="sc1"))
        msgs.append(_msg(300_200, text="wow", mtype="super_chat", mid="sc2"))
        msgs.append(_msg(300_300, text="nice", mid="n1"))

        moments = detect_moments(msgs, bucket_seconds=30, min_messages=99)
        assert moments
        assert any("superchat_burst" in m["triggers"] for m in moments)

    def test_no_moments_for_steady_chat(self):
        msgs = [_msg(i * 30_000, text="steady", mid=f"m{i}") for i in range(20)]
        assert detect_moments(msgs, bucket_seconds=30) == []

    def test_no_timestamps_returns_empty(self):
        msgs = [{"comment": "hi", "message_id": "1"}]
        assert detect_moments(msgs) == []

    def test_analyze_messages_includes_moments(self):
        msgs = []
        for i in range(10):
            msgs.append(_msg(i * 30_000 + 100, text="normal msg", mid=f"base-{i}"))
        for j in range(15):
            msgs.append(
                _msg(
                    300_000 + j * 100,
                    text="POG clutch",
                    mid=f"spike-{j}",
                    uid=f"U{j}",
                    name=f"U{j}",
                )
            )

        a = analyze_messages(msgs, top=5, moments_bucket_seconds=30)
        assert a.summary["notable_moments"] >= 1
        assert a.notable_moments
        assert a.notable_moments[0]["youtube_t"]
        assert a.notable_moments[0]["start_seconds"] == 300
