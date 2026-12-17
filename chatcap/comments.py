from __future__ import annotations

import re
import threading
from datetime import datetime
from itertools import islice
from typing import Any, cast

from .downloader import _Downloader
from .utils import is_shorts_url
from .worker_control import _Stop


class _YDLLogger:
    """Keeps yt-dlp from writing to the terminal (which Textual owns)."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...

    def warning(self, msg: str) -> None:
        self.problems.append(re.sub(r"^(WARNING:\s*)?(\[\w+\]\s*)?", "", msg).strip())

    def error(self, msg: str) -> None:
        self.problems.append(re.sub(r"^(ERROR:\s*)?(\[\w+\]\s*)?", "", msg).strip())


def _ytdlp_error_hint(msg: str) -> str:
    """Actionable hint for yt-dlp failures that have a known remedy."""
    if "403" in msg:
        return (
            " — YouTube returned HTTP 403 (bot check, login required, or rate"
            " limit). Try updating yt-dlp (pip install -U yt-dlp), retrying"
            " later, or another network."
        )
    return ""


class CommentScraper:
    """Scrapes all regular comments (top-level + replies) of a video with yt-dlp.

    yt-dlp only hands back comments at the very end, so its internal comment
    generator is wrapped (best effort) to emit them as they arrive.
    """

    def __init__(self, video_url: str, stop: threading.Event) -> None:
        self.dl = _Downloader()
        self.video_url = video_url
        self.stop = stop
        self.is_shorts = is_shorts_url(video_url)
        self.finished_reason = ""
        self.n_top = 0
        self.n_reply = 0
        self._ytdlp_seen_ids: set[str] = set()

    def _convert(self, c: dict) -> dict:
        author = (c.get("author") or "").strip()
        name = author.lstrip("@") or "Unknown User"
        handle = author if author.startswith("@") else "@" + name.replace(" ", "")
        iso, date = "", ""
        ts = c.get("timestamp")
        if isinstance(ts, (int, float)):
            dt = datetime.fromtimestamp(ts)
            iso, date = dt.isoformat(), dt.strftime("%Y-%m-%d")
        parent = c.get("parent")
        msg = {
            "user_id": c.get("author_id", ""),
            "user_display_name": name,
            "user_handle": handle,
            "datetime": iso,
            "timestamp": date,
            "comment": self.dl._normalize_text(c.get("text") or ""),
            "message_type": "comment",
            "like_count": c.get("like_count") or 0,
            "is_reply": parent not in (None, "root"),
            "parent_id": "" if parent in (None, "root") else parent,
            "is_pinned": bool(c.get("is_pinned")),
            "is_favorited": bool(c.get("is_favorited")),
            "author_is_uploader": bool(c.get("author_is_uploader")),
            "author_thumbnail": c.get("author_thumbnail", ""),
            "message_id": c.get("id", ""),
            "badges": [],
            "purchase_amount": "",
            "video_offset_ms": "0",
        }
        if self.is_shorts:
            msg["is_shorts"] = True
        return msg

    def _try_native(
        self, emit, skip_ids: set[str] | None = None
    ) -> tuple[int, Exception | None]:
        """Run the native Innertube scrape; return (new_count, error).

        ``skip_ids`` (comment ids already emitted by yt-dlp) are filtered
        out so a partial yt-dlp capture can be *completed* by the native
        pass without emitting duplicates; returned/counter counts only
        include genuinely new comments.
        """
        from .innertube_comments import InnertubeCommentScraper

        skipped_top = skipped_reply = 0

        def filtered(m: dict) -> None:
            nonlocal skipped_top, skipped_reply
            mid = m.get("message_id")
            if mid and skip_ids and str(mid) in skip_ids:
                if m.get("is_reply"):
                    skipped_reply += 1
                else:
                    skipped_top += 1
                return
            emit(m)

        native = InnertubeCommentScraper(self.video_url, self.stop, downloader=self.dl)
        native_error: Exception | None = None
        try:
            native.run(filtered)
        except _Stop:
            raise
        except Exception as e:  # noqa: BLE001 - caller falls back / reports
            native_error = e
        new_top = max(0, native.n_top - skipped_top)
        new_reply = max(0, native.n_reply - skipped_reply)
        count = new_top + new_reply
        self.n_top += new_top
        self.n_reply += new_reply
        if count > 0:
            if native_error is not None:
                self.finished_reason = (
                    f"Stopped early ({native_error}). "
                    f"Got {self.n_top} comments + {self.n_reply} replies."
                )
            else:
                self.finished_reason = native.finished_reason
        return count, native_error

    def run(self, emit) -> None:
        """Calls emit(message_dict) for every comment; returns when done/stopped.

        Shorts are scraped with the native Innertube client first (their
        watch page may not expose comments to yt-dlp); if that yields
        nothing, the yt-dlp path is used as a fallback. For regular videos
        yt-dlp goes first (its extraction info is richer), but if it fails
        — outright (e.g. HTTP 403 from its Innertube ``next`` call) or
        part-way through pagination — the native client is tried as a
        rescue. After a partial yt-dlp capture the native pass only emits
        comments yt-dlp did not already deliver.
        """
        self._native_hint = ""
        if self.is_shorts:
            count, native_error = self._try_native(emit)
            if count > 0:
                return
            self._native_hint = (
                f" (native Shorts scrape failed: {native_error})"
                if native_error
                else ""
            )
            yt_error = self._run_ytdlp(emit)
            if yt_error is not None:
                if self.n_top + self.n_reply == 0:
                    raise RuntimeError(f"{yt_error}{self._native_hint}")
                self.finished_reason = (
                    f"Stopped early ({yt_error}). "
                    f"Got {self.n_top} comments + {self.n_reply} replies."
                )
            return

        yt_error = self._run_ytdlp(emit)
        if yt_error is None:
            return
        prior = self.n_top + self.n_reply
        count, native_error = self._try_native(emit, skip_ids=self._ytdlp_seen_ids)
        if count > 0:
            if prior > 0:
                self.finished_reason = (
                    f"yt-dlp stopped early ({yt_error[:100]}); native rescue "
                    f"completed the rest. Got {self.n_top} comments + "
                    f"{self.n_reply} replies."
                )
            return
        if prior > 0:
            # Keep the partial capture; just report why it is partial.
            self.finished_reason = (
                f"Stopped early ({yt_error}). "
                f"Got {self.n_top} comments + {self.n_reply} replies."
            )
            return
        detail = (
            f" (native scrape also failed: {native_error})"
            if native_error
            else " (native scrape found no comments)"
        )
        raise RuntimeError(f"{yt_error}{detail}")

    def _run_ytdlp(self, emit) -> str | None:
        """Run yt-dlp extraction; return its error message, or None on success.

        Emitted comment ids are remembered in ``self._ytdlp_seen_ids`` so a
        later native rescue pass can skip duplicates.
        """
        import yt_dlp

        video_id = self.dl.extract_video_id(self.video_url)
        url = f"https://www.youtube.com/watch?v={video_id}"
        seen: set[str] = set()
        self._ytdlp_seen_ids = seen

        def push(c: dict) -> None:
            cid = c.get("id") or id(c)
            if cid in seen:
                return
            seen.add(str(cid))
            if self.stop.is_set():
                raise _Stop
            m = self._convert(c)
            if m["is_reply"]:
                self.n_reply += 1
            else:
                self.n_top += 1
            emit(m)

        patched: tuple[type, Any, bool] | None = None
        try:
            from yt_dlp.extractor.youtube import YoutubeIE

            orig = YoutubeIE._get_comments
            own = "_get_comments" in YoutubeIE.__dict__

            def _get_comments_wrapped(self, *a, **k):
                def _gen():
                    for c in orig(self, *a, **k):
                        push(c)
                        yield c

                return islice(_gen(), None)

            YoutubeIE._get_comments = _get_comments_wrapped
            patched = (YoutubeIE, orig, own)
        except Exception:
            patched = None

        logger = _YDLLogger()
        opts = {
            "quiet": True,
            "logger": logger,
            "skip_download": True,
            "getcomments": True,
            "noplaylist": True,
            "ignore_no_formats_error": True,
            "extractor_args": {
                "youtube": {"max_comments": ["all"], "comment_sort": ["top"]}
            },
        }
        info: dict[str, Any] = {}
        error: Exception | None = None
        try:
            with yt_dlp.YoutubeDL(cast(Any, opts)) as ydl:
                raw = ydl.extract_info(url, download=False) or {}
                info = cast(dict[str, Any], raw)
        except _Stop:
            return
        except Exception as e:  # noqa: BLE001
            error = e
        finally:
            if patched is not None:
                cls, orig_fn, own = patched
                if own:
                    cls._get_comments = orig_fn
                else:
                    delattr(cls, "_get_comments")

        if self.stop.is_set():
            return
        for c in info.get("comments") or []:
            push(c)

        total = self.n_top + self.n_reply
        if error is not None:
            msg = str(error).replace("ERROR: ", "")
            return f"{msg}{_ytdlp_error_hint(msg)}"
        if total == 0:
            hint = f" ({logger.problems[-1]})" if logger.problems else ""
            hint += getattr(self, "_native_hint", "")
            self.finished_reason = f"No comments found — they may be disabled{hint}."
        else:
            self.finished_reason = f"{self.n_top} comments + {self.n_reply} replies."
        return None
