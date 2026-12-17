import contextlib
from datetime import datetime

from yt_chat_downloader import YouTubeChatDownloader

from .utils import extract_video_id as _extract_video_id
from .utils import is_shorts_url


class _Downloader(YouTubeChatDownloader):
    """Fix renderer type detection and timestamps from yt_chat_downloader."""

    def extract_video_id(self, url: str) -> str:
        """Extract video ID, with support for YouTube Shorts URLs."""
        vid = _extract_video_id(url)
        if vid:
            return vid
        return super().extract_video_id(url)

    @staticmethod
    def is_shorts_url(url: str) -> bool:
        return is_shorts_url(url)

    def _parse_message_renderer(self, renderer, video_offset="0"):
        m = super()._parse_message_renderer(renderer, video_offset)
        if m:
            if m.get("timestamp") in ("", "0:00") and m.get("datetime"):
                with contextlib.suppress(ValueError):
                    m["timestamp"] = datetime.fromisoformat(m["datetime"]).strftime(
                        "%H:%M:%S"
                    )
            if "purchaseAmountText" in renderer:
                m["message_type"] = "super_chat"
            elif "headerSubtext" in renderer or "headerPrimaryText" in renderer:
                m["message_type"] = "membership"
        return m
