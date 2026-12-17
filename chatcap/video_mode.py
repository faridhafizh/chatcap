"""Detect what kind of YouTube video a URL points at and pick a capture mode.

``detect_mode`` is best-effort and never raises for ordinary network/parse
failures: when the page cannot be inspected it falls back to URL-only signals
(Shorts URLs -> comments, everything else -> live chat, which is the
historical Chatcap default). Callers may force a mode with ``--mode``.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

from .utils import extract_video_id, is_shorts_url

# Capture modes understood across the CLI, batch processor and watch mode.
MODE_AUTO = "auto"
MODE_LIVE = "live"
MODE_COMMENTS = "comments"
MODES = (MODE_AUTO, MODE_LIVE, MODE_COMMENTS)


@dataclass
class VideoDetection:
    url: str
    video_id: str | None = None
    is_shorts: bool = False
    is_live_now: bool = False
    is_live: bool = False  # isLive flag (also true for finished streams)
    is_upcoming_premiere: bool = False
    has_live_chat: bool | None = None  # None = unknown (page not inspected)
    has_comments: bool | None = None
    title: str = ""

    @property
    def kind(self) -> str:
        if self.is_upcoming_premiere and not self.is_live_now:
            return "upcoming_premiere"
        if self.is_live_now:
            return "live"
        if self.is_shorts:
            return "shorts"
        if self.has_live_chat is False and self.has_comments is not False:
            return "regular"
        if self.is_live:
            return "replay"
        if self.has_live_chat:
            return "replay"
        if self.has_comments is False and self.has_live_chat is None:
            return "unknown"
        if self.has_live_chat is None and self.has_comments is None:
            return "unknown"
        return "regular"

    @property
    def recommended_mode(self) -> str:
        """Mode to start with when the user asked for ``auto``."""
        if self.is_live_now:
            return MODE_LIVE
        if self.is_shorts:
            return MODE_COMMENTS
        if self.has_live_chat is False:
            return MODE_COMMENTS
        # Historical default (live + replay/premiere) and unknown pages.
        return MODE_LIVE


def normalize_mode(mode: str | None, *, comment_mode: bool = False) -> str:
    """Resolve legacy ``comment_mode`` + new ``mode`` into one mode string."""
    if comment_mode and not mode:
        return MODE_COMMENTS
    mode = (mode or MODE_AUTO).lower()
    if mode == "comment":  # extension-side spelling
        return MODE_COMMENTS
    if mode in MODES:
        return mode
    raise ValueError(f"unknown mode: {mode!r} (expected one of {', '.join(MODES)})")


def choose_mode(
    preferred: str | None,
    detection: VideoDetection,
    *,
    comment_mode: bool = False,
) -> str:
    """Return the concrete mode (``live``/``comments``) to start with."""
    mode = normalize_mode(preferred, comment_mode=comment_mode)
    if mode == MODE_AUTO:
        return detection.recommended_mode
    return mode


# ---------------------------------------------------------------------------
# HTML signals (pure, unit-testable)
# ---------------------------------------------------------------------------

_LIVE_NOW_RE = re.compile(r'"isLiveNow"\s*:\s*true')
_IS_LIVE_RE = re.compile(r'"isLive"\s*:\s*true')
_UPCOMING_RES = (
    re.compile(r'"isUpcoming"\s*:\s*true'),
    re.compile(r'"scheduledStartTimestamp"\s*:\s*"[^"]+"'),
)
_TITLE_RE = re.compile(r'<meta name="title" content="([^"]*)">')


def classify_html(html: str, url: str) -> VideoDetection:
    """Classify a video from its page HTML + URL (no network I/O)."""
    det = VideoDetection(url=url)
    det.video_id = extract_video_id(url)
    det.is_shorts = is_shorts_url(url)
    if html:
        det.is_live_now = bool(_LIVE_NOW_RE.search(html))
        det.is_live = det.is_live_now or bool(_IS_LIVE_RE.search(html))
        det.is_upcoming_premiere = any(rx.search(html) for rx in _UPCOMING_RES)
        m = _TITLE_RE.search(html)
        det.title = m.group(1) if m else ""
    return det


# ---------------------------------------------------------------------------
# Continuation-token discovery in ytInitialData (mirrors the extension)
# ---------------------------------------------------------------------------


def _continuation_score(path: str, target_id: str, kind: str) -> int:
    path = path.lower()
    target = (target_id or "").lower()
    if kind == "chat":
        if "livechat" in path or "conversationbar" in path:
            return 10
        if "live-chat" in target or "chat" in target:
            return 10
        return 0
    if "commentsection" in path or "comments-section" in target:
        return 10
    if "comment" in path:
        return 8
    if "itemsectionrenderer" in path:
        return 2
    return 0


def _find_continuations(obj, kind: str) -> str:
    """Best-scoring continuation token for ``kind`` ('chat'/'comments')."""
    best = ""
    best_score = 0

    def walk(node, path):
        nonlocal best, best_score
        if isinstance(node, dict):
            command = node.get("continuationCommand") or (
                node.get("continuationEndpoint") or {}
            ).get("continuationCommand")
            token = None
            if isinstance(command, dict):
                token = command.get("token")
            if not token:
                nxt = node.get("nextContinuationData")
                if isinstance(nxt, dict):
                    token = nxt.get("continuation")
            if not token and isinstance(node.get("continuation"), str):
                token = node["continuation"]
            if token:
                cmd = command if isinstance(command, dict) else {}
                inner = (cmd.get("command") or {}).get("showReloadUiCommand") or {}
                score = _continuation_score(path, inner.get("targetId", ""), kind)
                if score > best_score:
                    best, best_score = token, score
            for key, value in node.items():
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for item in node:
                walk(item, path)

    walk(obj, "")
    return best


def find_comment_continuation(initial_data) -> str:
    """Continuation token that opens the comments section, or ``""``."""
    return _find_continuations(initial_data, "comments")


def find_chat_continuation(initial_data) -> str:
    """Continuation token that opens live chat, or ``""``."""
    return _find_continuations(initial_data, "chat")


# ---------------------------------------------------------------------------
# Live detection (fetch + classify)
# ---------------------------------------------------------------------------


def detect_mode(url: str, *, downloader=None) -> VideoDetection:
    """Fetch the video page once and classify it. Never raises."""
    det = VideoDetection(url=url)
    det.video_id = extract_video_id(url)
    det.is_shorts = is_shorts_url(url)
    if not det.video_id:
        return det
    try:
        from .downloader import _Downloader

        dl = downloader or _Downloader()
        page_url = (
            f"https://www.youtube.com/shorts/{det.video_id}"
            if det.is_shorts
            else f"https://www.youtube.com/watch?v={det.video_id}"
        )
        html = dl.fetch_html(page_url)
    except Exception:  # noqa: BLE001 - detection must not block capture
        return det

    classified = classify_html(html, url)
    det.is_live_now = classified.is_live_now
    det.is_live = classified.is_live
    det.is_upcoming_premiere = classified.is_upcoming_premiere
    det.title = classified.title

    with contextlib.suppress(Exception):
        _api_key, _version, yid = dl.extract_innertube_params(html)
        if yid:
            det.has_live_chat = bool(find_chat_continuation(yid))
            det.has_comments = bool(find_comment_continuation(yid))
    return det
