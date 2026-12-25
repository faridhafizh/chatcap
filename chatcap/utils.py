import hashlib
import re
from collections.abc import Callable
from functools import lru_cache


def make_filter(
    keywords: list[str] | None, users: list[str] | None
) -> Callable[[dict], bool]:
    keywords = [k.lower() for k in (keywords or []) if k]
    users = [u.lower() for u in (users or []) if u]

    def predicate(msg: dict) -> bool:
        if not keywords and not users:
            return True
        comment = (msg.get("comment") or msg.get("message") or "").lower()
        name = (msg.get("user_display_name") or msg.get("author") or "").lower()
        uid = (msg.get("user_id") or "").lower()
        if keywords and any(k in comment for k in keywords):
            return True
        return bool(users and any(u in name or u in uid for u in users))

    return predicate


PALETTE = [
    "bright_cyan",
    "bright_magenta",
    "bright_green",
    "bright_yellow",
    "bright_blue",
    "bright_red",
    "cyan",
    "magenta",
    "green",
    "yellow",
    "blue",
    "red",
]
PLAIN_TYPES = {"text", "comment", "chat", "textmessage"}


SHORTS_PATTERNS = (
    r"(?:youtube\.com|m\.youtube\.com)/shorts/([^&\n?#/]+)",
    r"youtu\.be/shorts/([^&\n?#/]+)",
)

VIDEO_ID_PATTERNS = (
    *SHORTS_PATTERNS,
    r"(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/)([^&\n?#/]+)",
    r"youtube\.com/v/([^&\n?#/]+)",
    r"youtube\.com/live/([^&\n?#/]+)",
)


def is_shorts_url(url: str) -> bool:
    """Return True when the URL points to a YouTube Shorts page."""
    return any(re.search(pattern, url) for pattern in SHORTS_PATTERNS)


def extract_video_id(url: str) -> str | None:
    """Extract a YouTube video ID from common URL forms (including Shorts)."""
    if not url:
        return None
    for pattern in VIDEO_ID_PATTERNS:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    # Fallback: a bare 11-char-ish ID
    candidate = url.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{6,}", candidate):
        return candidate
    return None


@lru_cache(maxsize=4096)
def user_color(name: str) -> str:
    """Deterministically pick a colour for a username (cached per name)."""
    h = int(hashlib.sha256(name.encode("utf-8")).hexdigest(), 16)
    return PALETTE[h % len(PALETTE)]
