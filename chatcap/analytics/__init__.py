"""Chat Analytics & Statistics — offline analysis of saved chat JSON files.

The implementation is split into focused modules, but the public API
stays at ``chatcap.analytics`` for backwards compatibility.

Usage::

    chatcap analyze my_live_chat.json [--top 10] [--bucket 5m]
    python -m chatcap.analytics my_live_chat.json
"""

from __future__ import annotations

from .cli import analyze_main  # noqa: F401
from .constants import STOPWORDS  # noqa: F401
from .core import analyze_db, analyze_file, analyze_messages  # noqa: F401
from .loading import (  # noqa: F401
    iter_message_entries,
    iter_messages,
    load_messages,
    load_messages_from_db,
)
from .models import Analysis, LoadResult, UserStats  # noqa: F401
from .moments import detect_moments  # noqa: F401
from .rendering import (  # noqa: F401
    format_bar,
    print_tables,
    to_json_dict,
    to_markdown,
    write_json,
    write_markdown,
)
from .text import tokenize_words  # noqa: F401
