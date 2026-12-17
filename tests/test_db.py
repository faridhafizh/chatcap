"""Tests for chatcap.db — SQLite storage for captured messages."""

from __future__ import annotations

import json
import sqlite3

import pytest

from chatcap.analytics import analyze_main, analyze_messages, load_messages_from_db
from chatcap.db import ChatDatabase, video_id_from_url
from chatcap.db_cli import db_main


def _msg(
    mid="m1",
    uid="UC1",
    name="Alice",
    text="hello world",
    **extra,
):
    msg = {
        "user_id": uid,
        "user_display_name": name,
        "user_handle": f"@{name}",
        "datetime": "2026-11-02T14:00:00",
        "timestamp": "0:00:00",
        "comment": text,
        "message_type": "text",
        "message_id": mid,
        "video_offset_ms": "1000",
    }
    msg.update(extra)
    return msg


# --------------------------------------------------------------------------
# URL parsing
# --------------------------------------------------------------------------


class TestVideoId:
    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://www.youtube.com/watch?v=abc123", "abc123"),
            ("https://youtu.be/abc123", "abc123"),
            ("https://www.youtube.com/embed/abc123", "abc123"),
            ("https://www.youtube.com/v/abc123", "abc123"),
            ("https://www.youtube.com/shorts/abc123XYZ", "abc123XYZ"),
            ("https://m.youtube.com/shorts/abc123XYZ", "abc123XYZ"),
            ("https://www.youtube.com/shorts/abc123XYZ?feature=share", "abc123XYZ"),
            ("https://youtu.be/shorts/abc123XYZ", "abc123XYZ"),
            ("https://www.youtube.com/live/abc123XYZ", "abc123XYZ"),
            ("abc123", "abc123"),
        ],
    )
    def test_extract(self, url, expected):
        assert video_id_from_url(url) == expected


# --------------------------------------------------------------------------
# ChatDatabase
# --------------------------------------------------------------------------


class TestChatDatabase:
    def test_insert_dedupe_and_roundtrip(self, tmp_path):
        path = tmp_path / "chats.db"
        msg = _msg()
        with ChatDatabase(path, video_id="vid1") as db:
            assert db.insert(msg) is True
            assert db.insert(msg) is False  # duplicate message_id
            db.flush()
            assert db.count() == 1
            assert db.count("vid1") == 1
            assert db.count("other") == 0
            assert db.load_messages() == [msg]

    def test_raw_json_preserves_extra_fields(self, tmp_path):
        path = tmp_path / "chats.db"
        msg = _msg(
            mid="m-extra",
            is_favorited=True,
            author_thumbnail="https://example.test/a.jpg",
            unknown_field={"nested": [1, 2, 3]},
        )
        with ChatDatabase(path) as db:
            db.insert(msg)
            db.flush()
            loaded = db.load_messages()
        assert loaded == [msg]

    def test_insert_many_counts_and_video_scoping(self, tmp_path):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            added = db.insert_many([_msg(mid="a"), _msg(mid="b")], video_id="vid1")
            assert added == 2
            assert db.insert_many([_msg(mid="b")], video_id="vid1") == 0
            db.insert_many([_msg(mid="c", uid="UC2", name="Bob")], video_id="vid2")

            summaries = {s["video_id"]: s for s in db.video_summaries()}
            assert summaries["vid1"]["messages"] == 2
            assert summaries["vid2"]["messages"] == 1
            assert db.count("vid2") == 1
            assert len(db.load_messages("vid1")) == 2
            assert len(db.load_messages("vid2")) == 1

    def test_columns_are_normalized(self, tmp_path):
        path = tmp_path / "chats.db"
        msg = _msg(
            mid="m-cols",
            like_count="7",
            is_reply=True,
            badges=["Member (1 year)", "Moderator"],
            purchase_amount="$5.00",
        )
        with ChatDatabase(path) as db:
            db.insert(msg)
            db.flush()

        conn = sqlite3.connect(path)
        try:
            row = conn.execute(
                "SELECT like_count, is_reply, badges, purchase_amount, "
                "user_name, comment FROM messages"
            ).fetchone()
        finally:
            conn.close()
        assert row == (
            7,
            1,
            '["Member (1 year)", "Moderator"]',
            "$5.00",
            "Alice",
            "hello world",
        )

    def test_reopen_appends_and_dedupes(self, tmp_path):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            db.insert(_msg(mid="a"))
            db.flush()
        with ChatDatabase(path) as db:
            db.insert(_msg(mid="a"))
            db.insert(_msg(mid="b"))
            db.flush()
            assert db.count() == 2

    def test_missing_database_readonly_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            ChatDatabase(tmp_path / "nope.db", create=False)

    def test_readonly_rejects_writes(self, tmp_path):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            db.insert(_msg(mid="a"))
            db.flush()
        with ChatDatabase(path, create=False) as db:
            assert db.count() == 1
            with pytest.raises(sqlite3.OperationalError):
                db.insert(_msg(mid="b"))


# --------------------------------------------------------------------------
# Analytics integration
# --------------------------------------------------------------------------


class TestAnalyticsFromDb:
    def test_load_and_analyze(self, tmp_path):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            db.insert_many(
                [
                    _msg(mid="a", name="Alice", text="hello world"),
                    _msg(mid="b", name="Bob", text="hello again"),
                ],
                video_id="vid1",
            )

        res = load_messages_from_db(path)
        assert res.total_in_file == 2
        assert len(res.messages) == 2
        assert res.has_likes is False

        a = analyze_messages(res.messages, file_path=str(path))
        assert a.summary["total_messages"] == 2
        assert a.summary["unique_users"] == 2

    def test_load_scoped_by_video(self, tmp_path):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            db.insert_many([_msg(mid="a")], video_id="vid1")
            db.insert_many([_msg(mid="b", uid="UC2", name="Bob")], video_id="vid2")

        assert len(load_messages_from_db(path, "vid1").messages) == 1
        assert len(load_messages_from_db(path, "vid2").messages) == 1
        assert len(load_messages_from_db(path).messages) == 2

    def test_analyze_cli_accepts_db(self, tmp_path):
        path = tmp_path / "chats.db"
        out = tmp_path / "analytics.json"
        with ChatDatabase(path) as db:
            db.insert_many([_msg(mid="a"), _msg(mid="b")], video_id="vid1")

        rc = analyze_main(["--db", str(path), "--no-tables", "--json", str(out)])
        assert rc == 0
        report = json.loads(out.read_text(encoding="utf-8"))
        assert report["summary"]["total_messages"] == 2
        assert report["file"] == str(path)


# --------------------------------------------------------------------------
# `chatcap db` subcommands
# --------------------------------------------------------------------------


class TestDbCli:
    def test_list_shows_videos(self, tmp_path, capsys):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            db.insert_many([_msg(mid="a"), _msg(mid="b")], video_id="vid1")

        assert db_main(["list", str(path)]) == 0
        out = capsys.readouterr().out
        assert "vid1" in out
        assert "2" in out

    def test_export_writes_json(self, tmp_path, capsys):
        path = tmp_path / "chats.db"
        out = tmp_path / "exported.json"
        with ChatDatabase(path) as db:
            db.insert_many([_msg(mid="a"), _msg(mid="b")], video_id="vid1")

        assert db_main(["export", str(path), "-o", str(out)]) == 0
        data = json.loads(out.read_text(encoding="utf-8"))
        assert len(data) == 2
        assert data[0]["message_id"] == "a"
        assert "Wrote 2 messages" in capsys.readouterr().out

    def test_query_returns_rows(self, tmp_path, capsys):
        path = tmp_path / "chats.db"
        with ChatDatabase(path) as db:
            db.insert_many([_msg(mid="a"), _msg(mid="b")], video_id="vid1")

        assert db_main(["query", str(path), "SELECT COUNT(*) AS n FROM messages"]) == 0
        assert "2" in capsys.readouterr().out

    def test_missing_db_returns_error(self, tmp_path, capsys):
        assert db_main(["list", str(tmp_path / "nope.db")]) == 2
        assert "error" in capsys.readouterr().err.lower()
