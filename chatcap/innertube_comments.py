"""Native Innertube comment scraping (``youtubei/v1/next``).

This is the Python port of ``extension/src/core/parse-comments.js`` +
``innertube.js`` (``parseCommentsResponse``/``getCommentsPage``). It exists
mainly for YouTube Shorts, whose watch page does not expose a usable comment
continuation the way regular videos do: we fetch the Shorts page itself,
follow the comments-section continuation, switch the sort from Top to
Newest (Top returns a featured-only first page), and page through both
top-level comments and reply threads.

Both the modern ``commentViewModel`` + ``frameworkUpdates`` entity payloads
and the legacy ``commentRenderer`` shape are supported, including reply
tokens nested in button commands ("Show more replies").
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from .downloader import _Downloader
from .utils import extract_video_id, is_shorts_url
from .video_mode import find_comment_continuation
from .worker_control import _Stop

_NEXT_URL = "https://www.youtube.com/youtubei/v1/next?prettyPrint=false"


# ---------------------------------------------------------------------------
# Small helpers (ports of parse-utils.js / parse-comments.js)
# ---------------------------------------------------------------------------


def _text_from_runs(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"]
    return "".join(
        run.get("text", "") for run in node.get("runs") or [] if isinstance(run, dict)
    )


def parse_count(value: Any) -> int:
    """Parse counts such as ``1.2K``, ``42`` or ``1,234``."""
    text = str(value or "").strip().lower().replace(",", "")
    if not text:
        return 0
    multiplier = 1
    if text.endswith("k"):
        multiplier, text = 1_000, text[:-1]
    elif text.endswith("m"):
        multiplier, text = 1_000_000, text[:-1]
    elif text.endswith("b"):
        multiplier, text = 1_000_000_000, text[:-1]
    try:
        return int(float(text) * multiplier)
    except ValueError:
        return 0


def _parse_like_text(value: Any) -> int:
    cleaned = re.sub(r"[^\d.,kmb\s]", " ", str(value or ""), flags=re.I).strip()
    return parse_count(cleaned.split()[0]) if cleaned else 0


_RELATIVE_RE = re.compile(
    r"([\d.,]+)\s*(seconds?|secs?|minutes?|mins?|hours?|days?|minggu|jam|menit|detik|hari)\b",
    re.I,
)


def estimate_comment_datetime(relative_time: Any, now: datetime | None = None) -> str:
    """Estimate an ISO datetime from '2 hours ago' / '2 jam yang lalu'."""
    raw = str(relative_time or "").strip().lower()
    if not raw:
        return ""
    base = now or datetime.now(timezone.utc)
    if re.fullmatch(r"(just now|baru saja|sekarang)", raw):
        return base.isoformat()
    m = _RELATIVE_RE.search(raw)
    if not m:
        return ""
    try:
        amount = float(m.group(1).replace(",", "."))
    except ValueError:
        return ""
    unit = m.group(2).lower()
    if re.match(r"second|secs?|detik", unit):
        delta = timedelta(seconds=amount)
    elif re.match(r"minute|mins?|menit", unit):
        delta = timedelta(minutes=amount)
    elif re.match(r"hour|jam", unit):
        delta = timedelta(hours=amount)
    elif unit == "minggu":
        delta = timedelta(weeks=amount)
    else:
        delta = timedelta(days=amount)
    return (base - delta).isoformat()


def _dig(node: Any, *keys: str) -> Any:
    cur = node
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def token_from_node(node: Any) -> str:
    """Continuation token from the many shapes YouTube uses for it."""
    candidates = [
        _dig(
            node,
            "continuationItemRenderer",
            "continuationEndpoint",
            "continuationCommand",
            "token",
        ),
        _dig(
            node,
            "continuationItemRenderer",
            "button",
            "buttonRenderer",
            "command",
            "continuationCommand",
            "token",
        ),
        _dig(
            node,
            "continuationItemRenderer",
            "button",
            "buttonRenderer",
            "navigationEndpoint",
            "continuationCommand",
            "token",
        ),
        _dig(node, "continuationEndpoint", "continuationCommand", "token"),
        _dig(
            node, "button", "buttonRenderer", "command", "continuationCommand", "token"
        ),
        _dig(
            node,
            "button",
            "buttonRenderer",
            "navigationEndpoint",
            "continuationCommand",
            "token",
        ),
        _dig(node, "continuationCommand", "token"),
        _dig(node, "nextContinuationData", "continuation"),
    ]
    conts = node.get("continuations") if isinstance(node, dict) else None
    if isinstance(conts, list) and conts:
        first = conts[0] if isinstance(conts[0], dict) else {}
        candidates.append(_dig(first, "continuationCommand", "token"))
        candidates.append(_dig(first, "reloadContinuationData", "continuation"))
    if isinstance(node, dict) and isinstance(node.get("continuation"), str):
        candidates.append(node["continuation"])
    for cand in candidates:
        if isinstance(cand, str) and cand:
            return cand
    return ""


def collect_comment_entities(data: Any) -> dict[str, dict]:
    entities: dict[str, dict] = {}
    mutations = _dig(data, "frameworkUpdates", "entityBatchUpdate", "mutations") or []
    for mutation in mutations:
        if not isinstance(mutation, dict):
            continue
        payload = _dig(mutation, "payload", "commentEntityPayload")
        key = mutation.get("entityKey") or (payload or {}).get("key")
        if payload and key:
            entities[key] = payload
    return entities


def _base_message(**overrides: Any) -> dict:
    msg: dict[str, Any] = {
        "user_id": "",
        "user_display_name": "Unknown User",
        "user_handle": "",
        "datetime": "",
        "timestamp": "",
        "comment": "",
        "message_type": "comment",
        "like_count": 0,
        "is_reply": False,
        "parent_id": "",
        "is_pinned": False,
        "is_favorited": False,
        "author_is_uploader": False,
        "author_thumbnail": "",
        "message_id": "",
        "badges": [],
        "purchase_amount": "",
        "video_offset_ms": "0",
    }
    msg.update(overrides)
    return msg


def parse_comment_renderer(
    renderer: Any, *, is_reply: bool = False, parent_id: str = ""
) -> dict | None:
    if not isinstance(renderer, dict) or not renderer:
        return None
    author = _text_from_runs(renderer.get("authorText"))
    name = author.lstrip("@") or "Unknown User"
    handle = author if author.startswith("@") else ""
    iso = date = ""
    try:
        usec = int(renderer.get("publishedTimeUsec") or 0)
    except (TypeError, ValueError):
        usec = 0
    if usec > 0:
        dt = datetime.fromtimestamp(usec / 1_000_000, tz=timezone.utc)
        iso, date = dt.isoformat(), dt.strftime("%Y-%m-%d")
    thumbs = _dig(renderer, "authorThumbnail", "thumbnails") or []
    vote = renderer.get("voteCount") or {}
    return _base_message(
        user_id=renderer.get("authorExternalChannelId") or "",
        user_display_name=name,
        user_handle=handle,
        datetime=iso,
        timestamp=date,
        comment=_text_from_runs(renderer.get("contentText")),
        like_count=parse_count(vote.get("simpleText") or _text_from_runs(vote)),
        is_reply=is_reply,
        parent_id=parent_id if is_reply else "",
        is_pinned=bool(renderer.get("isPinned")),
        author_is_uploader=bool(renderer.get("authorIsChannelOwner")),
        author_thumbnail=(thumbs[0].get("url") or "") if thumbs else "",
        message_id=renderer.get("commentId") or "",
    )


def parse_comment_entity(
    payload: Any, *, is_reply: bool = False, parent_id: str = ""
) -> dict | None:
    if not isinstance(payload, dict) or not payload:
        return None
    props = payload.get("properties") or {}
    author = payload.get("author") or {}
    toolbar = payload.get("toolbar") or {}
    raw_name = author.get("displayName") or props.get("authorButtonA11y") or ""
    name = str(raw_name).lstrip("@").strip() or "Unknown User"
    handle = raw_name if str(raw_name).startswith("@") else ""
    relative = props.get("publishedTime") or ""
    estimated = estimate_comment_datetime(relative)
    try:
        reply_level = int(props.get("replyLevel") or 0)
    except (TypeError, ValueError):
        reply_level = 0
    reply = is_reply or reply_level > 0
    likes = (
        _parse_like_text(toolbar.get("likeCountNotliked"))
        or _parse_like_text(toolbar.get("likeCountA11y"))
        or _parse_like_text(toolbar.get("likeCountLiked"))
    )
    return _base_message(
        user_id=author.get("channelId") or "",
        user_display_name=name,
        user_handle=handle,
        datetime=estimated,
        timestamp=estimated[:10] if estimated else "",
        comment=_dig(props, "content", "content") or "",
        like_count=likes,
        is_reply=reply,
        parent_id=parent_id if reply else "",
        is_pinned=bool(props.get("isPinned")),
        author_is_uploader=bool(author.get("isCreator")),
        author_thumbnail=author.get("avatarThumbnailUrl") or "",
        message_id=props.get("commentId") or "",
        badges=["Verified"] if author.get("isVerified") else [],
        datetime_estimated=bool(estimated),
        relative_time=relative,
    )


def find_reply_token(thread: Any) -> str:
    token = _dig(
        thread,
        "replyButton",
        "buttonRenderer",
        "command",
        "continuationCommand",
        "token",
    )
    if token:
        return token
    replies = _dig(thread, "replies", "commentRepliesRenderer") or {}
    contents = replies.get("contents") or []
    return token_from_node(contents[0] if contents else replies)


def find_newest_sort_token(items: list) -> str:
    header = None
    for item in items or []:
        if isinstance(item, dict) and item.get("commentsHeaderRenderer"):
            header = item["commentsHeaderRenderer"]
            break
    menu = _dig(header, "sortMenu", "sortFilterSubMenuRenderer", "subMenuItems") or []
    for entry in menu:
        if re.search(r"newest", str(entry.get("title") or ""), re.I):
            return token_from_node(entry.get("serviceEndpoint"))
    return ""


def _view_model_key(thread: Any) -> str:
    return (
        _dig(thread, "commentViewModel", "commentViewModel", "commentKey")
        or _dig(thread, "commentViewModel", "commentKey")
        or ""
    )


def parse_comment_items_with_entities(
    items: list, entities: dict[str, dict], parent_id: str = ""
) -> dict:
    comments: list[dict] = []
    replies: list[dict] = []
    next_token = ""

    for item in items or []:
        if not isinstance(item, dict):
            continue
        if item.get("commentThreadRenderer"):
            thread = item["commentThreadRenderer"]
            key = _view_model_key(thread)
            msg = parse_comment_entity(entities.get(key)) if key else None
            if msg is None:  # legacy renderer nested in the thread
                msg = parse_comment_renderer(
                    thread.get("comment"), is_reply=False, parent_id=""
                )
            if msg:
                comments.append(msg)
            token = find_reply_token(thread)
            if token:
                replies.append(
                    {"parentId": msg["message_id"] if msg else "", "token": token}
                )
        elif item.get("commentViewModel"):
            vm = _dig(item, "commentViewModel", "commentViewModel") or item.get(
                "commentViewModel"
            )
            key = (vm or {}).get("commentKey") or ""
            msg = (
                parse_comment_entity(
                    entities.get(key), is_reply=bool(parent_id), parent_id=parent_id
                )
                if key
                else None
            )
            if msg:
                comments.append(msg)
        elif item.get("commentRenderer"):
            msg = parse_comment_renderer(
                item["commentRenderer"],
                is_reply=bool(parent_id),
                parent_id=parent_id,
            )
            if msg:
                comments.append(msg)
            token = find_reply_token(item["commentRenderer"])
            if token:
                replies.append(
                    {"parentId": msg["message_id"] if msg else "", "token": token}
                )
        elif item.get("continuationItemRenderer"):
            next_token = token_from_node(item["continuationItemRenderer"]) or next_token

    return {
        "comments": comments,
        "nextToken": next_token,
        "replies": replies,
        "sortToken": find_newest_sort_token(items or []),
    }


def _endpoint_items(endpoint: Any) -> list | None:
    if not isinstance(endpoint, dict):
        return None
    return _dig(
        endpoint, "reloadContinuationItemsCommand", "continuationItems"
    ) or _dig(endpoint, "appendContinuationItemsAction", "continuationItems")


_COMMENT_KEYS = (
    "commentRenderer",
    "commentThreadRenderer",
    "commentViewModel",
    "commentsHeaderRenderer",
)


def comment_items(data: Any) -> list:
    arrays: list[list] = []

    def add(value):
        if isinstance(value, list) and value:
            arrays.append(value)

    for endpoint in (data or {}).get("onResponseReceivedEndpoints") or []:
        add(_endpoint_items(endpoint))
    for endpoint in (data or {}).get("onResponseReceivedActions") or []:
        add(_endpoint_items(endpoint))
    contents = (data or {}).get("continuationContents") or {}
    if isinstance(contents, dict):
        for value in contents.values():
            if isinstance(value, dict):
                add(_dig(value, "content", "items"))
                add(value.get("items"))

    if not arrays:
        seen: set[int] = set()

        def walk(node):
            if id(node) in seen or not isinstance(node, (dict, list)):
                return
            seen.add(id(node))
            if isinstance(node, list) and any(
                isinstance(x, dict) and any(k in x for k in _COMMENT_KEYS) for x in node
            ):
                arrays.append(node)
                return
            values = node.values() if isinstance(node, dict) else node
            for value in values:
                walk(value)

        walk(data)
    return [item for arr in arrays for item in arr]


def parse_comments_response(data: Any, parent_id: str = "") -> dict:
    """Parse one ``youtubei/v1/next`` comments page into Chatcap messages."""
    items = comment_items(data)
    entities = collect_comment_entities(data)
    return parse_comment_items_with_entities(items, entities, parent_id)


# ---------------------------------------------------------------------------
# Page client + paging loop
# ---------------------------------------------------------------------------


class InnertubeCommentScraper:
    """Scrape comments via ``youtubei/v1/next`` (Shorts-first page fetch).

    Emits the exact same message schema as :class:`CommentScraper`, plus
    ``is_shorts: True`` when the source URL is a Shorts URL.
    """

    MAX_REPLY_PAGES = 100

    def __init__(
        self,
        video_url: str,
        stop: threading.Event,
        *,
        downloader: _Downloader | None = None,
    ) -> None:
        self.dl = downloader or _Downloader()
        self.video_url = video_url
        self.stop = stop
        self.is_shorts = is_shorts_url(video_url)
        self.finished_reason = ""
        self.n_top = 0
        self.n_reply = 0
        self._api_key = ""
        self._client_version = ""

    # -- transport ---------------------------------------------------------

    def _fetch_page(self, video_id: str, *, shorts: bool) -> tuple[str, Any]:
        url = (
            f"https://www.youtube.com/shorts/{video_id}"
            if shorts
            else f"https://www.youtube.com/watch?v={video_id}"
        )
        html = self.dl.fetch_html(url)
        api_key, version, yid = self.dl.extract_innertube_params(html)
        return version, yid, api_key

    def _post_next(self, token: str) -> dict:
        body = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": self._client_version or "2.20250312.04.00",
                    "hl": "en",
                    "gl": "US",
                }
            },
            "continuation": token,
        }
        req = urllib.request.Request(
            _NEXT_URL + f"&key={self._api_key}",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Youtube-Client-Name": "1",
                "X-Youtube-Client-Version": self._client_version,
                "User-Agent": "Mozilla/5.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))

    # -- main loop ---------------------------------------------------------

    def run(self, emit: Callable[[dict], None]) -> None:
        """Emit every comment/reply; returns when done or stopped."""
        video_id = extract_video_id(self.video_url) or self.dl.extract_video_id(
            self.video_url
        )
        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()

        def push(msg: dict) -> None:
            if self.is_shorts:
                msg["is_shorts"] = True
            mid = msg.get("message_id")
            if mid:
                if mid in seen_ids:
                    return
                seen_ids.add(mid)
            if self.stop.is_set():
                raise _Stop
            if msg.get("is_reply"):
                self.n_reply += 1
            else:
                self.n_top += 1
            emit(msg)

        # Locate a page that exposes a comment continuation. Shorts pages
        # are tried first for Shorts URLs, the watch page as a fallback
        # (and vice versa), mirroring detection in video_mode.
        token = ""
        order = [True, False] if self.is_shorts else [False, True]
        last_error: Exception | None = None
        for shorts_page in order:
            try:
                version, yid, api_key = self._fetch_page(video_id, shorts=shorts_page)
            except Exception as e:  # noqa: BLE001
                last_error = e
                continue
            self._client_version, self._api_key = version, api_key
            if not api_key:
                continue
            token = find_comment_continuation(yid) if yid else ""
            if token:
                break
        if not token:
            hint = f": {last_error}" if last_error else ""
            raise RuntimeError(f"No comments found — they may be disabled{hint}.")

        first_page = True
        while token and not self.stop.is_set():
            if token in seen_tokens:
                break
            seen_tokens.add(token)
            data = self._post_next(token)

            # First page is the "Top" sort (featured only, no pagination);
            # switch to "Newest" once to get the full chronological thread.
            if first_page:
                first_page = False
                sort_token = parse_comments_response(data)["sortToken"]
                if sort_token and sort_token not in seen_tokens:
                    token = sort_token
                    continue

            parsed = parse_comments_response(data)
            for comment in parsed["comments"]:
                push(comment)

            for reply in parsed["replies"]:
                reply_token = reply["token"]
                reply_pages = 0
                while (
                    reply_token
                    and reply_token not in seen_tokens
                    and reply_pages < self.MAX_REPLY_PAGES
                    and not self.stop.is_set()
                ):
                    seen_tokens.add(reply_token)
                    reply_pages += 1
                    try:
                        reply_data = self._post_next(reply_token)
                    except Exception:  # noqa: BLE001 - one bad reply page != fatal
                        break
                    reply_parsed = parse_comments_response(
                        reply_data, reply.get("parentId", "")
                    )
                    for message in reply_parsed["comments"]:
                        push(message)
                    reply_token = reply_parsed["nextToken"]

            token = parsed["nextToken"]

        total = self.n_top + self.n_reply
        if total == 0:
            self.finished_reason = "No comments found — they may be disabled."
        else:
            self.finished_reason = f"{self.n_top} comments + {self.n_reply} replies."
