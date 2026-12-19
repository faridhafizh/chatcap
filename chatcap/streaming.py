from __future__ import annotations

import contextlib
import re
import threading
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from dateutil import parser as date_parser

from .downloader import _Downloader
from .utils import is_shorts_url


class NoLiveChatError(RuntimeError):
    """The video has no live-chat continuation (regular video, Shorts, ...).

    Kept distinct from other failures so callers can fall back to scraping
    regular comments instead of surfacing a hard error.
    """


class ChatStreamer:
    """Generator-based live-chat streamer built on YouTubeChatDownloader's helpers.

    NOTE: YouTubeChatDownloader.download_chat() is NOT a generator. It blocks until
    the whole chat is fetched (never, for a live stream) and returns a list, so it
    can't be used to stream messages into a UI. This class re-implements the
    polling loop and yields each message as soon as it arrives.
    """

    def __init__(
        self,
        video_url: str,
        stop: threading.Event,
        *,
        resume_state: dict[str, Any] | None = None,
        on_state: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.dl = _Downloader()
        self.video_url = video_url
        self.stop = stop
        self.status = ""
        self.finished_reason = ""
        self.resume_state = resume_state or {}
        self.on_state = on_state
        self.state: dict[str, Any] = {}

    def _get(self, api_key: str, version: str, cont: str, live: bool) -> dict:
        return self.dl.get_live_chat_data(
            api_key, version, cont, is_live=live, retries=3
        )

    @staticmethod
    def _timeout_s(data: dict, default: float) -> float:
        """Honour YouTube's suggested poll delay (timeoutMs), clamped to 1–5 s."""
        found: list[int] = []

        def walk(o):
            if found:
                return
            if isinstance(o, dict):
                v = o.get("timeoutMs")
                if v is not None:
                    try:
                        found.append(int(v))
                        return
                    except (TypeError, ValueError):
                        pass
                for x in o.values():
                    walk(x)
            elif isinstance(o, list):
                for x in o:
                    walk(x)

        walk(data)
        if not found:
            return default
        return min(5.0, max(1.0, found[0] / 1000.0))

    def _stream_start(self, html: str, video_id: str) -> float | None:
        """Unix time at which the live stream started (None if unknown)."""
        m = re.search(r'"startTimestamp"\s*:\s*"([^"]+)"', html)
        if m:
            try:
                return date_parser.isoparse(m.group(1)).timestamp()
            except (ValueError, OverflowError):
                pass
        try:
            info = self.dl.get_video_info(video_id)
            ts = info.get("release_timestamp") or info.get("timestamp")
            return float(ts) if ts else None
        except Exception:
            return None

    def _stamp(self, m: dict, start: float) -> None:
        """Rewrite a live message's timestamp as elapsed stream time (H:MM:SS)."""
        try:
            ms = int((datetime.fromisoformat(m["datetime"]).timestamp() - start) * 1000)
        except (KeyError, ValueError, TypeError):
            return
        m["timestamp"] = ("-" if ms < 0 else "") + self.dl.ms_to_timestamp(abs(ms))
        m["video_offset_ms"] = str(ms)

    def _emit_state(self, **fields: Any) -> None:
        self.state.update(fields)
        if self.on_state:
            # State persistence is best-effort; never kill capture.
            with contextlib.suppress(Exception):
                self.on_state(dict(self.state))

    def messages(self) -> Iterator[dict]:
        dl, stop = self.dl, self.stop
        video_id = dl.extract_video_id(self.video_url)
        shorts = is_shorts_url(self.video_url)
        page_url = f"https://www.youtube.com/watch?v={video_id}"

        self.status = "Fetching Shorts page…" if shorts else "Fetching video page…"
        html = dl.fetch_html(page_url)
        api_key, version, yid = dl.extract_innertube_params(html)
        if not api_key:
            raise RuntimeError("Could not extract the YouTube innertube API key.")
        if not yid:
            raise RuntimeError("Could not extract ytInitialData from the page.")
        cont = dl.find_continuation(yid)
        if not cont:
            if shorts:
                raise NoLiveChatError(
                    "No live-chat continuation found for this Shorts. "
                    "Try --comment to scrape comments instead."
                )
            raise NoLiveChatError(
                "No live-chat continuation found — does this video have chat?"
            )

        looks_live = bool(re.search(r'"isLive"\s*:\s*true', html))
        live = looks_live

        resume = (
            self.resume_state if self.resume_state.get("video_id") == video_id else {}
        )
        resumed = False
        if resume.get("continuation"):
            # Trust the saved mode when present; otherwise keep detected mode.
            if isinstance(resume.get("is_live"), bool):
                live = bool(resume["is_live"])
            cont = str(resume["continuation"])
            resumed = True

        self.status = "Resuming chat…" if resumed else "Connecting to chat…"
        try:
            data = self._get(api_key, version, cont, live)
        except Exception as e:
            if resumed:
                # Stale continuation/token mismatch — fall back to a fresh one.
                live = looks_live
                cont = dl.find_continuation(yid) or cont
                data = self._get(api_key, version, cont, live)
                resumed = False
                self.status = "Connecting to chat…"
            elif "400" not in str(e):
                raise
            else:
                live = not live
                data = self._get(api_key, version, cont, live)

        start = None
        if live:
            saved_start = resume.get("start_timestamp")
            if resumed and isinstance(saved_start, (int, float)):
                start = float(saved_start)
            else:
                start = self._stream_start(html, video_id)

        seen_ids: set[str] = set()
        seen_conts: set[str] = set()
        if resumed:
            for key in ("seen_conts", "seen_conts_tail"):
                for c in resume.get(key) or []:
                    if isinstance(c, str) and c:
                        seen_conts.add(c)
        idle_polls = 0
        consecutive_errors = 0
        self.status = "live" if live else "replay"
        self._emit_state(
            video_id=video_id,
            continuation=cont,
            is_live=live,
            start_timestamp=start,
            last_offset_ms=resume.get("last_offset_ms"),
            status=self.status,
        )

        while not stop.is_set():
            msgs, _ = dl.parse_live_chat_messages(data)
            last_offset_ms = self.state.get("last_offset_ms")
            for m in msgs:
                mid = m.get("message_id")
                if mid:
                    if mid in seen_ids:
                        continue
                    seen_ids.add(mid)
                if start is not None:
                    self._stamp(m, start)
                off = m.get("video_offset_ms")
                try:
                    if off is not None and str(off) != "":
                        last_offset_ms = int(float(str(off)))
                except (TypeError, ValueError):
                    pass
                yield m

            nxt = dl.extract_next_continuation(data)
            if not nxt:
                if not live:
                    self.finished_reason = "End of replay."
                    self._emit_state(
                        continuation=cont,
                        finished_reason=self.finished_reason,
                        last_offset_ms=last_offset_ms,
                        status="ended",
                    )
                    return
                idle_polls += 1
                if idle_polls >= 5:
                    try:
                        fresh = dl.find_continuation(
                            dl.extract_innertube_params(dl.fetch_html(page_url))[2]
                        )
                        if fresh:
                            nxt, idle_polls = fresh, 0
                    except Exception:
                        pass
                if not nxt:
                    self._emit_state(
                        continuation=cont,
                        last_offset_ms=last_offset_ms,
                        status=self.status,
                    )
                    if stop.wait(5):
                        return
                    nxt = cont
            else:
                idle_polls = 0

            if not live and nxt in seen_conts:
                self.finished_reason = "End of replay."
                self._emit_state(
                    continuation=cont,
                    finished_reason=self.finished_reason,
                    last_offset_ms=last_offset_ms,
                    status="ended",
                )
                return
            seen_conts.add(nxt)
            # Keep state small.
            if len(seen_conts) > 5000:
                seen_conts = set(list(seen_conts)[-2000:])
            cont = nxt
            self._emit_state(
                continuation=cont,
                is_live=live,
                start_timestamp=start,
                last_offset_ms=last_offset_ms,
                seen_conts=list(seen_conts)[-200:],
                status=self.status,
            )

            delay = self._timeout_s(data, 1.0) if live else 0.08
            if stop.wait(delay):
                return

            # Fetch next page with retry/backoff for network hiccups.
            fetched = False
            while not fetched and not stop.is_set():
                try:
                    data = self._get(api_key, version, cont, live)
                    if consecutive_errors:
                        # Recovered after hiccup(s): restore normal status.
                        self.status = "live" if live else "replay"
                        self._emit_state(status=self.status, continuation=cont)
                    consecutive_errors = 0
                    fetched = True
                    break
                except Exception as e:
                    consecutive_errors += 1
                    backoff = min(30.0, 2.0 * (2 ** min(consecutive_errors - 1, 4)))
                    self.status = f"Network hiccup ({consecutive_errors}): {e}"
                    self._emit_state(status=self.status, continuation=cont)
                    if stop.wait(backoff):
                        return
                    # After repeated failures, refresh page/params and continuation.
                    if consecutive_errors % 3 == 0:
                        try:
                            html = dl.fetch_html(page_url)
                            api_key2, version2, yid2 = dl.extract_innertube_params(html)
                            if api_key2 and version2:
                                api_key, version = api_key2, version2
                            fresh = dl.find_continuation(yid2) if yid2 else None
                            if fresh:
                                cont = fresh
                                self._emit_state(continuation=cont, status=self.status)
                        except Exception:
                            # Keep trying with the last known continuation.
                            pass
                    # Replay mode: fail after too many consecutive errors.
                    if not live and consecutive_errors >= 8:
                        raise
                    # Otherwise loop and retry.
            if not fetched:
                return

