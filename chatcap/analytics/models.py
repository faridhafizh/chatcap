"""Dataclass models for analytics results."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class LoadResult:
    messages: list[dict] = field(default_factory=list)
    skipped: int = 0
    total_in_file: int = 0
    has_likes: bool = False
    is_comment_mode: bool = False


@dataclass
class UserStats:
    name: str = ""
    handle: str = ""
    user_id: str = ""
    messages: int = 0
    likes_received: int = 0
    chars: int = 0
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    first_label: str = ""
    last_label: str = ""
    types: Counter = field(default_factory=Counter)


@dataclass
class Analysis:
    summary: dict = field(default_factory=dict)
    most_active_users: list[dict] = field(default_factory=list)
    most_repeated_words: list[dict] = field(default_factory=list)
    most_repeated_emojis: list[dict] = field(default_factory=list)
    most_liked: list[dict] = field(default_factory=list)
    most_liked_available: bool = False
    most_liked_note: str = ""
    timeline: list[dict] = field(default_factory=list)
    peak_activity: dict = field(default_factory=dict)
    participation_ranking: list[dict] = field(default_factory=list)
    notable_moments: list[dict] = field(default_factory=list)
    moments_note: str = ""
    skipped: int = 0
    total_in_file: int = 0
    file_path: str = ""
