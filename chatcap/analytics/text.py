"""Text tokenization for word / emoji frequency metrics."""

from __future__ import annotations

from .constants import _EMOJI_RE, _MENTION_RE, _PUNCT_RE, _URL_RE, STOPWORDS


def tokenize_words(text: str) -> tuple[list[str], list[str]]:
    """Split text into (words, emojis) using the planned clean+stopwords rules.

    - Lowercase, strip URLs and @mentions.
    - Split on whitespace; strip punctuation from each token (internal
      hyphens/apostrophes collapsed away).
    - Drop stopwords and tokens shorter than 3 chars.
    - Emojis (incl. ZWJ sequences) are returned separately.
    """
    if not text:
        return [], []
    emojis = _EMOJI_RE.findall(text)
    # Keep multi-char emoji sequences together; simple findall is fine here.
    cleaned = _URL_RE.sub(" ", text)
    cleaned = _MENTION_RE.sub(" ", cleaned)
    # One punctuation pass also removes emoji (they are non-word characters),
    # replacing the old separate emoji-sub pass over the whole text.
    cleaned = _PUNCT_RE.sub(" ", cleaned)
    words = []
    stopwords = STOPWORDS
    for tok in cleaned.lower().split():
        if len(tok) < 3 or tok in stopwords:
            continue
        words.append(tok)
    return words, emojis
