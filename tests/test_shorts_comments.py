"""Tests for native Innertube Shorts comment parsing (innertube_comments)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from chatcap.innertube_comments import (
    InnertubeCommentScraper,
    estimate_comment_datetime,
    parse_comments_response,
)

SHORTS_URL = "https://www.youtube.com/shorts/vid12345678"


def _entity(key, cid, content, author=None, toolbar=None, **props_extra):
    props = {
        "commentId": cid,
        "content": {"content": content},
        "publishedTime": "2 hours ago",
    }
    props.update(props_extra)
    return {
        "entityKey": key,
        "payload": {
            "commentEntityPayload": {
                "properties": props,
                "author": author or {"channelId": "UC1", "displayName": "@alice"},
                "toolbar": toolbar or {},
            }
        },
    }


MODERN_PAGE = {
    "onResponseReceivedEndpoints": [
        {
            "reloadContinuationItemsCommand": {
                "continuationItems": [
                    {
                        "commentsHeaderRenderer": {
                            "sortMenu": {
                                "sortFilterSubMenuRenderer": {
                                    "subMenuItems": [
                                        {
                                            "title": "Top",
                                            "serviceEndpoint": {
                                                "continuationCommand": {
                                                    "token": "top-tok"
                                                }
                                            },
                                        },
                                        {
                                            "title": "Newest",
                                            "serviceEndpoint": {
                                                "continuationCommand": {
                                                    "token": "newest-tok"
                                                }
                                            },
                                        },
                                    ]
                                }
                            }
                        }
                    },
                    {
                        "commentThreadRenderer": {
                            "commentViewModel": {
                                "commentViewModel": {"commentKey": "k1"}
                            },
                            "replies": {
                                "commentRepliesRenderer": {
                                    "contents": [
                                        {
                                            "continuationItemRenderer": {
                                                "button": {
                                                    "buttonRenderer": {
                                                        "command": {
                                                            "continuationCommand": {
                                                                "token": "reply-tok"
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    ]
                                }
                            },
                        }
                    },
                    {"commentViewModel": {"commentViewModel": {"commentKey": "k2"}}},
                    {
                        "continuationItemRenderer": {
                            "continuationEndpoint": {
                                "continuationCommand": {"token": "page-2"}
                            }
                        }
                    },
                ]
            }
        }
    ],
    "frameworkUpdates": {
        "entityBatchUpdate": {
            "mutations": [
                _entity(
                    "k1",
                    "c1",
                    "top level",
                    {
                        "channelId": "UC1",
                        "displayName": "@alice",
                        "isCreator": True,
                        "isVerified": True,
                    },
                    {"likeCountNotliked": "42"},
                ),
                _entity("k2", "c2", "second"),
            ]
        }
    },
}

LEGACY_PAGE = {
    "onResponseReceivedActions": [
        {
            "appendContinuationItemsAction": {
                "continuationItems": [
                    {
                        "commentRenderer": {
                            "commentId": "c9",
                            "authorText": {"runs": [{"text": "@bob"}]},
                            "authorExternalChannelId": "UC9",
                            "publishedTimeUsec": "1700000000000000",
                            "contentText": {"runs": [{"text": "legacy hi"}]},
                            "voteCount": {"simpleText": "1.2K"},
                            "isPinned": True,
                            "replyButton": {
                                "buttonRenderer": {
                                    "command": {
                                        "continuationCommand": {"token": "legacy-reply"}
                                    }
                                }
                            },
                        }
                    }
                ]
            }
        }
    ]
}


class TestParseCommentsResponse:
    def test_modern_thread_entities_and_tokens(self):
        result = parse_comments_response(MODERN_PAGE)
        assert [c["message_id"] for c in result["comments"]] == ["c1", "c2"]
        c1 = result["comments"][0]
        assert c1["user_display_name"] == "alice"
        assert c1["user_handle"] == "@alice"
        assert c1["like_count"] == 42
        assert c1["author_is_uploader"] is True
        assert c1["badges"] == ["Verified"]
        assert result["nextToken"] == "page-2"
        assert result["sortToken"] == "newest-tok"
        assert result["replies"] == [{"parentId": "c1", "token": "reply-tok"}]

    def test_legacy_renderer(self):
        result = parse_comments_response(LEGACY_PAGE)
        (c,) = result["comments"]
        assert c["message_id"] == "c9"
        assert c["comment"] == "legacy hi"
        assert c["like_count"] == 1200
        assert c["is_pinned"] is True
        assert c["datetime"] == "2023-11-14T22:13:20+00:00"
        assert result["replies"] == [{"parentId": "c9", "token": "legacy-reply"}]

    def test_reply_entity_gets_parent(self):
        page = {
            "onResponseReceivedEndpoints": [
                {
                    "appendContinuationItemsAction": {
                        "continuationItems": [
                            {
                                "commentViewModel": {
                                    "commentViewModel": {"commentKey": "k3"}
                                }
                            }
                        ]
                    }
                }
            ],
            "frameworkUpdates": {
                "entityBatchUpdate": {
                    "mutations": [_entity("k3", "r1", "a reply", replyLevel=1)]
                }
            },
        }
        (c,) = parse_comments_response(page, "c1")["comments"]
        assert c["is_reply"] is True and c["parent_id"] == "c1"

    def test_deep_walk_finds_bare_view_model_arrays(self):
        # No onResponseReceivedEndpoints: items nested somewhere deep.
        page = {
            "somePanel": {
                "content": {
                    "items": [
                        {"commentViewModel": {"commentViewModel": {"commentKey": "k2"}}}
                    ]
                }
            },
            "frameworkUpdates": {
                "entityBatchUpdate": {"mutations": [_entity("k2", "c2", "second")]}
            },
        }
        (c,) = parse_comments_response(page)["comments"]
        assert c["message_id"] == "c2"


class TestEstimateDatetime:
    def test_indonesian_units(self):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        assert (
            estimate_comment_datetime("2 jam yang lalu", now)
            == (now - timedelta(hours=2)).isoformat()
        )
        assert (
            estimate_comment_datetime("3 hari lalu", now)
            == (now - timedelta(days=3)).isoformat()
        )

    def test_just_now_and_unknown(self):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        assert estimate_comment_datetime("baru saja", now) == now.isoformat()
        assert estimate_comment_datetime("sometime", now) == ""


class _FakeDownloader:
    """Minimal downloader for InnertubeCommentScraper page fetching."""

    def fetch_html(self, url):
        return "<html>fake</html>"

    def extract_innertube_params(self, html):
        initial = {
            "engagementPanels": [
                {
                    "commentSectionRenderer": {
                        "contents": [
                            {
                                "continuationItemRenderer": {
                                    "continuationEndpoint": {
                                        "continuationCommand": {"token": "c-tok0"}
                                    }
                                }
                            }
                        ]
                    }
                }
            ]
        }
        return "APIKEY", "2.2026.01.01", initial

    def extract_video_id(self, url):
        return "vid12345678"


class TestInnertubeScraperLoop:
    def test_pages_replies_and_shorts_flag(self):
        scraper = InnertubeCommentScraper(
            SHORTS_URL, threading.Event(), downloader=_FakeDownloader()
        )
        header_page = {
            "onResponseReceivedEndpoints": [
                {
                    "reloadContinuationItemsCommand": {
                        "continuationItems": [
                            {
                                "commentsHeaderRenderer": {
                                    "sortMenu": {
                                        "sortFilterSubMenuRenderer": {
                                            "subMenuItems": [
                                                {
                                                    "title": "Newest",
                                                    "serviceEndpoint": {
                                                        "continuationCommand": {
                                                            "token": "newest-tok"
                                                        }
                                                    },
                                                }
                                            ]
                                        }
                                    }
                                }
                            }
                        ]
                    }
                }
            ]
        }
        reply_page = {
            "onResponseReceivedEndpoints": [
                {
                    "appendContinuationItemsAction": {
                        "continuationItems": [
                            {
                                "commentViewModel": {
                                    "commentViewModel": {"commentKey": "k3"}
                                }
                            }
                        ]
                    }
                }
            ],
            "frameworkUpdates": {
                "entityBatchUpdate": {
                    "mutations": [_entity("k3", "r1", "a reply", replyLevel=1)]
                }
            },
        }
        pages = {
            "c-tok0": header_page,
            "newest-tok": MODERN_PAGE,
            "reply-tok": reply_page,
            "page-2": {"onResponseReceivedEndpoints": []},
        }

        def fake_post(token):
            return pages[token]

        scraper._post_next = fake_post  # type: ignore[method-assign]
        out: list[dict] = []
        scraper.run(out.append)

        assert [m["message_id"] for m in out] == ["c1", "c2", "r1"]
        assert all(m["is_shorts"] is True for m in out)
        assert out[2]["is_reply"] is True and out[2]["parent_id"] == "c1"
        assert scraper.n_top == 2 and scraper.n_reply == 1
        assert scraper.finished_reason == "2 comments + 1 replies."
