"""Capture orchestration shared by the TUI app, batch processor and watch.

``run_capture`` starts in one mode (live chat or comments) and, when
fallback is allowed, makes a single hop to the other mode if the first one
turns out to be unavailable:

- live chat -> comments when the video has no live-chat continuation
  (regular videos, Shorts, premieres without chat, ...), signalled by
  :class:`NoLiveChatError`.
- comments -> live chat when the comment scrape produced nothing *and*
  mode detection saw a live-chat continuation (e.g. a live stream whose
  user picked Comments by mistake under ``--mode auto``).

At most one fallback hop happens, so the two modes can never ping-pong.
Explicit ``--no-fallback`` restores the strict single-mode behaviour.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from .comments import CommentScraper
from .streaming import ChatStreamer, NoLiveChatError
from .video_mode import (
    MODE_AUTO,
    MODE_COMMENTS,
    MODE_LIVE,
    VideoDetection,
    choose_mode,
    detect_mode,
    normalize_mode,
)


@dataclass
class CaptureResult:
    mode_used: str  # concrete mode that produced the final output
    finished_reason: str = ""
    fell_back: bool = False
    fallback_reason: str = ""
    detection: VideoDetection | None = None
    streamer: ChatStreamer | None = None  # for resume-state persistence
    scraper: object = None


def default_streamer_factory(url, stop, *, resume_state=None, on_state=None):
    return ChatStreamer(url, stop, resume_state=resume_state, on_state=on_state)


def default_scraper_factory(url, stop):
    return CommentScraper(url, stop)


def run_capture(
    url: str,
    stop: threading.Event,
    emit: Callable[[dict], None],
    *,
    mode: str | None = None,
    comment_mode: bool = False,
    auto_fallback: bool = True,
    resume_state: dict | None = None,
    on_state: Callable[[dict], None] | None = None,
    on_fallback: Callable[[str, str], None] | None = None,
    detect_fn: Callable[[str], VideoDetection] = detect_mode,
    streamer_factory: Callable = default_streamer_factory,
    scraper_factory: Callable = default_scraper_factory,
) -> CaptureResult:
    """Run one capture session, falling back once if needed (see module doc)."""
    preferred = normalize_mode(mode, comment_mode=comment_mode)

    detection: VideoDetection | None = None
    if preferred == MODE_AUTO:
        detection = detect_fn(url)
        initial = choose_mode(preferred, detection)
    else:
        initial = preferred

    emitted = 0

    def counting_emit(msg: dict) -> None:
        nonlocal emitted
        emitted += 1
        emit(msg)

    def announce(reason: str, target_mode: str) -> None:
        if on_fallback is not None:
            on_fallback(reason, target_mode)

    result = CaptureResult(mode_used=initial, detection=detection)

    def run_live() -> str:
        streamer = streamer_factory(
            url, stop, resume_state=resume_state, on_state=on_state
        )
        result.streamer = streamer
        for msg in streamer.messages():
            counting_emit(msg)
        return streamer.finished_reason

    def run_comments() -> str:
        scraper = scraper_factory(url, stop)
        result.scraper = scraper
        scraper.run(counting_emit)
        return scraper.finished_reason

    if initial == MODE_LIVE:
        try:
            result.finished_reason = run_live()
            return result
        except NoLiveChatError as e:
            if not auto_fallback or stop.is_set() or emitted:
                raise
            announce(f"No live chat ({e}); falling back to comments…", MODE_COMMENTS)
            result.fell_back = True
            result.fallback_reason = str(e)
            result.mode_used = MODE_COMMENTS
            result.finished_reason = run_comments()
            return result

    def fallback_to_live(reason_text: str, det: VideoDetection) -> CaptureResult:
        announce(
            (
                "No comments found; falling back to live chat…"
                if det.is_live_now
                else (
                    "No comments found; falling back to chat replay…"
                    if reason_text.startswith("No comments found")
                    else f"Comments failed ({reason_text}); falling back to live chat…"
                )
            ),
            MODE_LIVE,
        )
        result.detection = det
        result.fell_back = True
        result.fallback_reason = reason_text
        result.mode_used = MODE_LIVE
        result.finished_reason = run_live()
        return result

    # initial == MODE_COMMENTS
    try:
        reason = run_comments()
    except RuntimeError as e:
        live_det = _live_fallback_detection(
            auto_fallback, stop, emitted, detection, url, detect_fn
        )
        if live_det is None:
            raise
        return fallback_to_live(str(e), live_det)
    if emitted == 0 and reason.startswith("No comments found"):
        live_det = _live_fallback_detection(
            auto_fallback, stop, emitted, detection, url, detect_fn
        )
        if live_det is None:
            result.finished_reason = reason
            return result
        return fallback_to_live(reason, live_det)

    result.finished_reason = reason
    return result


def _live_fallback_detection(
    auto_fallback, stop, emitted, detection, url, detect_fn
) -> VideoDetection | None:
    """Detection confirming live chat exists, or None when no hop is allowed.

    Detection is consulted lazily (only when comments produced nothing) and
    the hop is only allowed when it positively saw a chat continuation.
    """
    if not auto_fallback or stop.is_set() or emitted:
        return None
    det = detection if detection is not None else detect_fn(url)
    return det if det.has_live_chat is True else None
