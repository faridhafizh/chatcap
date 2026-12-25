"""Offline, lightweight comment-sentiment classification.

Two engines, no required third-party dependency:

* **Lexicon** (always available) — a curated Indonesian + English keyword
  list with phrase matching, negation flipping (``tidak bagus`` /
  ``not good``) and emoji counts. ``compound`` is a dampened ratio
  ``(pos - neg) / (pos + neg + 2)`` in [-1, 1], so one strong word in a
  long comment still reads clearly.
* **VADER** (optional, ``pip install -e ".[ml]"``) — the classic
  pure-Python social-media sentiment analyser (~750 kB wheel, no model
  files, works fully offline). When importable it is *ensembled* with the
  lexicon: ``compound = 0.5 * vader + 0.5 * lexicon``. Averaging matters
  for bilingual chats — VADER alone scores most Indonesian comments as
  neutral, the lexicon alone misses English nuance (Caps, ``!!!`` …).

Force one engine with ``classify(text, engine="lexicon")`` /
``engine="vader"``, or the ``CHATCAP_SENTIMENT_ENGINE`` environment
variable. Labels use the usual VADER thresholds (+/-0.05).

>>> classify("terima kasih, keren banget, mantap!", engine="lexicon")["label"]
'POSITIVE'
>>> classify("videonya jelek banget, kecewa", engine="lexicon")["label"]
'NEGATIVE'
"""

from __future__ import annotations

import contextlib
import os
import re

LABEL_POSITIVE = "POSITIVE"
LABEL_NEGATIVE = "NEGATIVE"
LABEL_NEUTRAL = "NEUTRAL"

ENGINES = ("hybrid", "lexicon", "vader")

# Single-word lexicons (lowercase, no punctuation). Keep the two sets disjoint.
POSITIVE_WORDS = frozenset(
    {
        # Indonesian (incl. common YouTube slang)
        "keren",
        "mantap",
        "hebat",
        "terbaik",
        "bagus",
        "baik",
        "senang",
        "suka",
        "cinta",
        "lucu",
        "gacor",
        "seru",
        "menarik",
        "bermanfaat",
        "membantu",
        "salut",
        "bangga",
        "puas",
        "asyik",
        "ngakak",
        "wkwk",
        "haha",
        "hahaha",
        # English
        "good",
        "great",
        "love",
        "loved",
        "awesome",
        "fantastic",
        "amazing",
        "nice",
        "perfect",
        "excellent",
        "best",
        "thanks",
        "thank",
        "beautiful",
        "wonderful",
        "happy",
        "enjoy",
        "brilliant",
        "cool",
        "lol",
    }
)

NEGATIVE_WORDS = frozenset(
    {
        # Indonesian
        "jelek",
        "buruk",
        "payah",
        "bosan",
        "membosankan",
        "kecewa",
        "sedih",
        "marah",
        "benci",
        "gagal",
        "sampah",
        "lemah",
        "salah",
        # English
        "bad",
        "worst",
        "hate",
        "hated",
        "awful",
        "terrible",
        "horrible",
        "ugly",
        "disappointed",
        "disappointing",
        "sad",
        "angry",
        "poor",
        "boring",
        "sucks",
        "suck",
        "stupid",
        "dumb",
    }
)

# Multi-word phrases are matched (and consumed) before single words, so
# "keren banget" counts once as a phrase instead of also matching "keren".
POSITIVE_PHRASES = (
    "terima kasih",
    "thank you",
    "good job",
    "mantap banget",
    "keren banget",
    "terbaik banget",
    "sehat selalu",
    "sukses selalu",
    "semangat terus",
)
NEGATIVE_PHRASES = (
    "jelek banget",
    "buruk banget",
    "membosankan banget",
    "not good",
    "very bad",
    "so bad",
    "really bad",
)

# A sentiment word right after one of these flips polarity.
NEGATIONS = frozenset(
    {
        "tidak",
        "enggak",
        "nggak",
        "ga",
        "gak",
        "bukan",
        "belum",
        "jangan",
        "tak",
        "never",
        "not",
        "no",
        "dont",
        "cant",
        "wont",
    }
)

POSITIVE_EMOJI = ("😂", "🤣", "😍", "❤️", "❤", "👍", "🔥", "🙏", "🥰", "😊", "🎉")
NEGATIVE_EMOJI = ("😡", "😢", "👎", "💔", "😞", "😠", "🤬")

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")

# Phrases sorted longest-first once, instead of re-sorting on every message.
_PHRASES_SORTED = tuple(
    sorted(
        [(p, True) for p in POSITIVE_PHRASES] + [(p, False) for p in NEGATIVE_PHRASES],
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

_VADER_ANALYSER = None
_VADER_TRIED = False


def _load_vader():
    """Return a cached VADER analyser, or None when it is not installed."""
    global _VADER_ANALYSER, _VADER_TRIED
    if _VADER_TRIED:
        return _VADER_ANALYSER
    _VADER_TRIED = True
    try:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    except Exception:  # noqa: BLE001 - optional dependency: any failure = absent
        return None
    _VADER_ANALYSER = SentimentIntensityAnalyzer()
    return _VADER_ANALYSER


def _resolve_engine(engine: str | None) -> str:
    requested = (
        engine or os.environ.get("CHATCAP_SENTIMENT_ENGINE") or "hybrid"
    ).lower()
    if requested == "lexicon":
        return "lexicon"
    if requested not in ENGINES:
        requested = "hybrid"
    # "hybrid" / "vader" both need VADER; fall back to lexicon when absent.
    return requested if _load_vader() is not None else "lexicon"


def _normalise(text: str) -> str:
    lowered = text.lower().replace("'", "")
    return " " + _TOKEN_SPLIT.sub(" ", lowered).strip() + " "


def _lexicon_scores(text: str) -> tuple[int, int, int, float]:
    """Return (pos, neg, neu, compound) from the keyword lexicon."""
    pos = sum(text.count(emoji) for emoji in POSITIVE_EMOJI)
    neg = sum(text.count(emoji) for emoji in NEGATIVE_EMOJI)

    normalised = _normalise(text)
    for phrase, is_positive in _PHRASES_SORTED:
        hits = normalised.count(f" {phrase} ")
        if not hits:
            continue
        if is_positive:
            pos += hits
        else:
            neg += hits
        normalised = normalised.replace(f" {phrase} ", " ")

    tokens = normalised.split()
    neu = 0
    previous = ""
    for token in tokens:
        word_pos = token in POSITIVE_WORDS
        word_neg = token in NEGATIVE_WORDS
        if previous in NEGATIONS and (word_pos or word_neg):
            word_pos, word_neg = word_neg, word_pos
        if word_pos:
            pos += 1
        elif word_neg:
            neg += 1
        else:
            neu += 1
        previous = token

    compound = (pos - neg) / (pos + neg + 2) if (pos or neg) else 0.0
    return pos, neg, neu, compound


def _label_for(compound: float) -> str:
    if compound > 0.05:
        return LABEL_POSITIVE
    if compound < -0.05:
        return LABEL_NEGATIVE
    return LABEL_NEUTRAL


def classify(text: str, engine: str | None = None) -> dict:
    """Classify one comment's sentiment.

    Returns a dict with ``label`` (``POSITIVE``/``NEGATIVE``/``NEUTRAL``),
    ``compound`` (float in [-1, 1]), word counts ``pos``/``neg``/``neu``
    (lexicon token counts; on the pure-VADER engine these are estimated
    from VADER's proportions), and the ``engine`` actually used.
    """
    text = "" if text is None else str(text)
    if not text.strip():
        return {
            "label": LABEL_NEUTRAL,
            "compound": 0.0,
            "pos": 0,
            "neg": 0,
            "neu": 0,
            "engine": "lexicon",
        }

    resolved = _resolve_engine(engine)
    pos, neg, neu, lex_compound = _lexicon_scores(text)

    if resolved == "lexicon":
        compound = lex_compound
    else:
        analyser = _load_vader()
        if analyser is None:  # requested vader but it vanished — stay safe
            resolved, compound = "lexicon", lex_compound
        else:
            scores = analyser.polarity_scores(text)
            compound = scores["compound"]
            if resolved == "hybrid":
                compound = 0.5 * compound + 0.5 * lex_compound
                # Keep the lexicon word counts — they stay meaningful for
                # Indonesian text that VADER cannot score at all.
            else:
                # Pure VADER: estimate word counts from its proportions.
                approx_total = max(pos + neg + neu, 1)
                pos = round(scores["pos"] * approx_total)
                neg = round(scores["neg"] * approx_total)
                neu = round(scores["neu"] * approx_total)

    return {
        "label": _label_for(compound),
        "compound": round(max(-1.0, min(1.0, compound)), 3),
        "pos": int(pos),
        "neg": int(neg),
        "neu": int(neu),
        "engine": resolved,
    }


def message_text(msg: dict) -> str:
    """Extract the display text from a captured message dict."""
    return str(msg.get("comment") or msg.get("message") or msg.get("text") or "")


def classify_message(msg: dict, engine: str | None = None) -> dict:
    """Attach ``msg["_sentiment"]`` in place and return it ({} for empty text)."""
    text = message_text(msg)
    if not text.strip():
        msg.pop("_sentiment", None)
        return {}
    result = classify(text, engine=engine)
    msg["_sentiment"] = result
    return result


def summarise(results) -> dict:
    """Aggregate classify() results: label counts + mean compound score."""
    counts = {LABEL_POSITIVE: 0, LABEL_NEGATIVE: 0, LABEL_NEUTRAL: 0}
    compound_sum = 0.0
    total = 0
    for result in results or ():
        if not isinstance(result, dict):
            continue
        label = result.get("label")
        if label not in counts:
            continue
        counts[label] += 1
        total += 1
        with contextlib.suppress(TypeError, ValueError):
            compound_sum += float(result.get("compound") or 0.0)
    return {
        "positive": counts[LABEL_POSITIVE],
        "negative": counts[LABEL_NEGATIVE],
        "neutral": counts[LABEL_NEUTRAL],
        "total": total,
        "avg_compound": round(compound_sum / total, 3) if total else 0.0,
    }
