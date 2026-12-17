"""Tests for the offline sentiment classifier (lexicon + optional VADER)."""

from __future__ import annotations

import importlib.util

import pytest

from chatcap.sentiment import (
    NEGATIVE_PHRASES,
    NEGATIVE_WORDS,
    POSITIVE_PHRASES,
    POSITIVE_WORDS,
    classify,
    classify_message,
    summarise,
)

LEX = {"engine": "lexicon"}


class TestLexicon:
    @pytest.mark.parametrize(
        ("text", "label"),
        [
            # Indonesian, incl. phrases and YouTube slang
            ("terima kasih, keren banget, mantap!", "POSITIVE"),
            ("video ini seru banget, gacor!", "POSITIVE"),
            ("wkwk lucu banget 😂", "POSITIVE"),
            ("videonya jelek banget, kecewa", "NEGATIVE"),
            ("membosankan banget, payah", "NEGATIVE"),
            ("tidak bagus sama sekali", "NEGATIVE"),  # negation flip (ID)
            ("komentarnya bermanfaat, membantu banget", "POSITIVE"),
            # English
            ("I love this awesome video, thank you!", "POSITIVE"),
            ("this is boring and terrible, I hate it", "NEGATIVE"),
            ("not good at all", "NEGATIVE"),  # negation flip / negative phrase
            ("nice short", "POSITIVE"),
            # Neutral / empty
            ("a reply about the weather today", "NEUTRAL"),
            ("video apa ini", "NEUTRAL"),
            ("", "NEUTRAL"),
            ("   ", "NEUTRAL"),
        ],
    )
    def test_labels(self, text, label):
        result = classify(text, **LEX)
        assert result["label"] == label
        assert result["engine"] == "lexicon"
        assert -1.0 <= result["compound"] <= 1.0

    def test_empty_has_zero_counts(self):
        result = classify("", **LEX)
        assert result == {
            "label": "NEUTRAL",
            "compound": 0.0,
            "pos": 0,
            "neg": 0,
            "neu": 0,
            "engine": "lexicon",
        }

    def test_phrase_consumed_not_double_counted(self):
        # "keren banget" is one phrase hit, not phrase + the word "keren".
        result = classify("keren banget", **LEX)
        assert result["pos"] == 1

    def test_balanced_words_are_neutral(self):
        result = classify("bagus tapi jelek", **LEX)
        assert result["label"] == "NEUTRAL"
        assert result["compound"] == 0.0

    def test_emoji_counts(self):
        assert classify("keren 😂😂", **LEX)["pos"] >= 3
        assert classify("jelek 😡", **LEX)["label"] == "NEGATIVE"

    def test_lexicons_are_disjoint(self):
        assert POSITIVE_WORDS.isdisjoint(NEGATIVE_WORDS)
        assert set(POSITIVE_PHRASES).isdisjoint(NEGATIVE_PHRASES)


class TestEngines:
    def test_hybrid_keeps_indonesian_positive(self, monkeypatch):
        # With or without VADER installed the Indonesian sentence stays
        # POSITIVE: pure VADER would call it neutral (unknown words).
        result = classify("terima kasih, keren banget, mantap!", engine="hybrid")
        assert result["label"] == "POSITIVE"
        assert result["engine"] in ("hybrid", "lexicon")

    def test_vader_request_falls_back_when_absent(self):
        result = classify("I love this awesome video!", engine="vader")
        assert result["label"] == "POSITIVE"
        if importlib.util.find_spec("vaderSentiment") is None:
            assert result["engine"] == "lexicon"
        else:
            assert result["engine"] == "vader"

    def test_env_var_forces_lexicon(self, monkeypatch):
        monkeypatch.setenv("CHATCAP_SENTIMENT_ENGINE", "lexicon")
        assert classify("keren banget")["engine"] == "lexicon"

    def test_unknown_engine_falls_back(self):
        result = classify("keren banget", engine="bogus")
        assert result["label"] == "POSITIVE"


class TestMessageHelpers:
    def test_classify_message_attaches_field(self):
        msg = {"comment": "mantap banget", "message_type": "comment"}
        result = classify_message(msg, **LEX)
        assert result["label"] == "POSITIVE"
        assert msg["_sentiment"] is result

    def test_classify_message_uses_message_fallback_field(self):
        msg = {"message": "jelek banget, kecewa"}
        assert classify_message(msg, **LEX)["label"] == "NEGATIVE"

    def test_classify_message_empty_text(self):
        msg = {"comment": "", "_sentiment": {"label": "POSITIVE"}}
        assert classify_message(msg, **LEX) == {}
        assert "_sentiment" not in msg

    def test_summarise(self):
        results = [
            classify("keren banget", **LEX),
            classify("jelek banget", **LEX),
            classify("halo dunia", **LEX),
            {"label": "POSITIVE", "compound": 1.0},
            {"bogus": True},
            "not-a-dict",
            None,
        ]
        summary = summarise(results)
        assert summary["positive"] == 2
        assert summary["negative"] == 1
        assert summary["neutral"] == 1
        assert summary["total"] == 4
        assert summary["avg_compound"] == pytest.approx(
            (results[0]["compound"] + results[1]["compound"] + 1.0) / 4
        )

    def test_summarise_empty(self):
        assert summarise([]) == {
            "positive": 0,
            "negative": 0,
            "neutral": 0,
            "total": 0,
            "avg_compound": 0.0,
        }
        assert summarise(None)["total"] == 0


class TestAppAccumulate:
    def test_resumed_message_without_sentiment_is_scored(self, tmp_path):
        from chatcap.app import ChatcapApp

        app = ChatcapApp(
            "https://www.youtube.com/watch?v=vid12345678",
            output_file=str(tmp_path / "out.json"),
        )
        msg = {"comment": "keren banget mantap", "message_type": "comment"}
        app._accumulate_stats(msg)
        assert msg["_sentiment"]["label"] == "POSITIVE"
        assert app._stat_sent_pos == 1
        assert app._stat_sent_compound > 0

    def test_empty_comment_not_counted_as_neutral(self, tmp_path):
        from chatcap.app import ChatcapApp

        app = ChatcapApp(
            "https://www.youtube.com/watch?v=vid12345678",
            output_file=str(tmp_path / "out.json"),
        )
        app._accumulate_stats({"comment": "", "message_type": "membership"})
        assert app._stat_sent_pos + app._stat_sent_neg + app._stat_sent_neu == 0
