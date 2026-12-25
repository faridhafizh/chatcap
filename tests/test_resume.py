"""Tests for continuation/resume persistence."""

from __future__ import annotations

import json
import threading

from chatcap.db import ChatDatabase
from chatcap.storage import load_resume_state, save_json_atomic, save_resume_state
from chatcap.streaming import ChatStreamer


class TestAtomicJsonSave:
    def test_list_input_writes_destination_and_leaves_no_temps(self, tmp_path):
        out = tmp_path / "chat.json"
        msgs = [{"message_id": "1", "comment": "hi"}]
        save_json_atomic(msgs, str(out), indent=None)
        assert json.loads(out.read_text(encoding="utf-8")) == msgs
        # A second (pretty) save overwrites in place.
        save_json_atomic(msgs + [{"message_id": "2"}], str(out))
        assert len(json.loads(out.read_text(encoding="utf-8"))) == 2
        assert list(tmp_path.glob("*.tmp")) == []

    def test_iterable_input_and_stale_temp_sweep(self, tmp_path):
        out = tmp_path / "chat.json"
        stale = tmp_path / ".chat.json.deadbeef.tmp"
        stale.write_text("partial", encoding="utf-8")
        save_json_atomic(iter([{"a": 1}]), str(out), indent=None)
        assert json.loads(out.read_text(encoding="utf-8")) == [{"a": 1}]
        assert not stale.exists()


class TestResumeStateStorage:
    def test_json_sidecar_roundtrip(self, tmp_path):
        out = tmp_path / "chat.json"
        state = {"video_id": "abc", "continuation": "cont1", "is_live": False}
        save_resume_state(str(out), state)
        loaded = load_resume_state(str(out))
        assert loaded == state

    def test_missing_or_corrupt_sidecar_returns_none(self, tmp_path):
        out = tmp_path / "chat.json"
        assert load_resume_state(str(out)) is None
        (tmp_path / "chat.state.json").write_text("{not json", encoding="utf-8")
        assert load_resume_state(str(out)) is None

    def test_db_resume_state_roundtrip(self, tmp_path):
        db_path = tmp_path / "chats.db"
        state = {"video_id": "abc", "continuation": "cont1", "is_live": True}
        with ChatDatabase(db_path) as db:
            db.set_resume_state("abc", state)
            assert db.get_resume_state("abc") == state
            assert db.get_resume_state("other") is None


class _FakeDownloader:
    def __init__(self):
        self.calls = []

    def extract_video_id(self, url):
        return "vid1"

    def fetch_html(self, url):
        return "<html>live</html>"

    def extract_innertube_params(self, html):
        return ("key", "v1", {"yid": True})

    def find_continuation(self, yid):
        return "fresh-cont"

    def get_live_chat_data(self, api_key, version, cont, is_live=False, retries=3):
        self.calls.append({"cont": cont, "is_live": is_live})
        if cont in ("fresh-cont", "resume-cont"):
            return {"kind": "page1"}
        return {"kind": "end"}

    def parse_live_chat_messages(self, data):
        if data.get("kind") == "page1":
            return (
                [
                    {
                        "message_id": "msg-1",
                        "user_id": "UC1",
                        "user_display_name": "Alice",
                        "comment": "hello",
                        "message_type": "text",
                        "video_offset_ms": "1000",
                        "datetime": "2026-01-01T00:00:01",
                    }
                ],
                None,
            )
        return ([], None)

    def extract_next_continuation(self, data):
        if data.get("kind") == "page1":
            return "next-cont"
        return None

    def ms_to_timestamp(self, ms):
        s = int(ms) // 1000
        return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


class TestChatStreamerResume:
    def test_uses_resume_continuation_and_emits_state(self, monkeypatch):
        stop = threading.Event()
        captured = []

        def fake_downloader():
            return _FakeDownloader()

        monkeypatch.setattr("chatcap.streaming._Downloader", _FakeDownloader)

        streamer = ChatStreamer(
            "https://www.youtube.com/watch?v=vid1",
            stop,
            resume_state={
                "video_id": "vid1",
                "continuation": "resume-cont",
                "is_live": False,
            },
            on_state=captured.append,
        )

        msgs = list(streamer.messages())
        assert len(msgs) == 1
        assert msgs[0]["message_id"] == "msg-1"

        # First API call should use the resumed continuation, not fresh-cont.
        assert streamer.dl.calls[0]["cont"] == "resume-cont"
        assert streamer.state["video_id"] == "vid1"
        assert streamer.state["continuation"] in ("next-cont", "resume-cont")
        assert streamer.finished_reason == "End of replay."
        assert captured  # got state updates

    def test_falls_back_when_resume_continuation_fails(self, monkeypatch):
        stop = threading.Event()

        class _FailFirst(_FakeDownloader):
            def get_live_chat_data(
                self, api_key, version, cont, is_live=False, retries=3
            ):
                if cont == "stale-cont":
                    raise RuntimeError("400 Bad Request")
                return super().get_live_chat_data(
                    api_key, version, cont, is_live=is_live, retries=retries
                )

        monkeypatch.setattr("chatcap.streaming._Downloader", _FailFirst)

        streamer = ChatStreamer(
            "https://www.youtube.com/watch?v=vid1",
            stop,
            resume_state={
                "video_id": "vid1",
                "continuation": "stale-cont",
                "is_live": False,
            },
        )

        msgs = list(streamer.messages())
        assert len(msgs) == 1
        # Should have retried with fresh continuation.
        assert any(c["cont"] == "fresh-cont" for c in streamer.dl.calls)
