<div align="center">

# 💬 Chatcap

**Capture YouTube live chat and comments from your terminal — in real time, saved as clean JSON.**

[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![TUI](https://img.shields.io/badge/UI-Textual-8A2BE2)](https://github.com/Textualize/textual)
[![Version](https://img.shields.io/badge/version-0.3.0-blue)](pyproject.toml)

</div>

---

## Overview

**Chatcap** is a lightweight command-line tool with a live terminal UI for capturing YouTube **live chat** and **video comments**. Give it a video URL and it will:

- stream chat messages to a colorful, scrollable terminal view as they arrive,
- continuously write everything to a structured JSON file, and
- exit cleanly without ever leaving you with a corrupted output file.

It works with live streams, stream replays (VODs), and regular video comment sections, including replies.

## Features

- 🔴 **Live chat streaming** — messages appear in real time, with YouTube's suggested poll delay respected.
- ⏪ **Replay support** — automatically detects live vs. replay and walks the full chat history of ended streams.
- 💬 **Full comment scraping** — `--comment` mode fetches all top-level comments *and* replies via `yt-dlp`.
- 💎 **Rich message types** — Super Chats and memberships are detected and highlighted separately from plain text.
- 🖥️ **Interactive TUI** — built with [Textual](https://github.com/Textualize/textual) and [Rich](https://github.com/Textualize/rich): per-user colors, live status bar, and a rolling log.
- 🪟 **Windows GUI** — optional PySide6/PyQt6 desktop window (`chatcap --gui`, install with `pip install -e ".[gui]"`) with the same capture pipeline, export, watch mode, and analytics.
- 💾 **Crash-safe saving** — JSON is written atomically (temp file + replace), throttled to about once per second, and force-saved on exit.
- ⏱️ **Stream-relative timestamps** — live messages are stamped with elapsed stream time (`H:MM:SS`) plus a `video_offset_ms` value.
- 🔁 **Resilient polling** — retries on transient errors with exponential backoff, de-duplicates messages by ID, refreshes continuation tokens when a live chat goes quiet, and re-syncs page/continuation state after repeated network hiccups.
- 🧭 **Timeline scrubber** — jump through captured messages in the TUI (follow-latest toggle, prev/next/home/end navigation, notable Super Chat/membership markers).

## Requirements

- Python **3.10** or newer
- Dependencies (installed automatically): `textual`, `rich`, `yt-dlp`, `yt-chat-downloader`, `python-dateutil`

## Installation

```bash
git clone https://github.com/faridhafizh/chatcap.git
cd chatcap

# (recommended) create a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -e .
```

This installs the `chatcap` command.

## Usage

```bash
chatcap <VIDEO_URL> [--comment] [-o OUTPUT]
```

Equivalent ways to run it:

```bash
chatcap "https://www.youtube.com/watch?v=VIDEO_ID"
python -m chatcap "https://www.youtube.com/watch?v=VIDEO_ID"
python main.py "https://www.youtube.com/watch?v=VIDEO_ID"
```

### Examples

```bash
# Capture a live stream's chat (saved to my_live_chat.json)
chatcap "https://www.youtube.com/watch?v=VIDEO_ID"

# Capture all comments and replies (saved to my_comments.json)
chatcap "https://www.youtube.com/watch?v=VIDEO_ID" --comment

# Choose your own output file
chatcap "https://www.youtube.com/watch?v=VIDEO_ID" -o stream_2026-11-02.json
```

### Command-line options

| Argument | Description | Default |
|---|---|---|
| `video_url` | YouTube video URL(s) | — |
| `--batch`, `-b` | File containing URLs (one per line, `#` comments ignored) | — |
| `--comment`, `--comments` | Scrape regular comments (including replies) instead of streaming live chat | off |
| `--mode` | `auto` (detect video type), `live`, or `comments` | `auto` |
| `--no-fallback` | Disable the automatic live↔comments fallback hop | off |
| `-o`, `--output` | Output JSON file path | `my_live_chat.json` / `my_comments.json` |
| `--db` | Write to a SQLite database instead of JSON (recommended for long/repeated captures) | — |
| `--append`, `-a` | Append to existing JSON output; also resumes from saved continuation state when available | off |
| `--keyword` | Filter by keyword (repeatable, case-insensitive substring) | — |
| `--user` | Filter by user name/id (repeatable, case-insensitive substring) | — |
| `--workers`, `-w` | Max parallel workers for batch mode | auto |

SQLite captures are deduped by `message_id` and store the full original message (`raw_json`) for round-tripping. For JSON captures, use `--append` to continue after an interruption (Chatcap saves a `.state.json` sidecar for continuation resume). Live captures also persist continuation/offset state during polling (with retry/backoff on network hiccups), so interrupted runs can resume more reliably.

**Auto mode & Shorts:** with the default `--mode auto`, Chatcap inspects the video first (live now / replay / upcoming premiere / Shorts / regular) and picks live chat when a chat continuation exists, otherwise comments. If the chosen mode turns out to be unavailable it falls back **once** to the other mode (e.g. a Shorts URL goes straight to comments; a live URL without chat falls back to comments) unless `--no-fallback` is given. Shorts comments are scraped with a native Innertube `youtubei/v1/next` client (modern `commentViewModel` entities + legacy renderers, newest-first, reply threads included) and tagged with `"is_shorts": true`; yt-dlp remains as a fallback scraper.

**Comment sentiment (offline ML):** every captured message with text is classified in real time as `POSITIVE` / `NEGATIVE` / `NEUTRAL` with a compound score in [-1, 1], stored as a `_sentiment` field on the saved message (so JSON/DB exports carry it). The TUI sidebar shows live label counts, an average score, and a small bar chart. Classification runs fully offline via `chatcap/sentiment.py`: a built-in Indonesian+English lexicon (phrase matching, negation flipping such as *tidak bagus* / *not good*, and emoji counts) needs no extra dependency. For stronger English nuance install the optional VADER engine with `pip install -e ".[ml]"` (pure Python, ~125 kB wheel, no model files); when present its score is ensembled 50/50 with the lexicon — which also keeps Indonesian comments scoring correctly. Force an engine with `CHATCAP_SENTIMENT_ENGINE=lexicon|vader|hybrid`.

### Keyboard shortcuts

| Key | Action |
|---|---|
| `q` or `Ctrl+C` | Quit (data is saved before exit) |
| `c` | Clear the on-screen log (messages keep being saved) |
| `h` | Show/hide the info sidebar (auto-hides on narrow terminals) |
| `t` | Cycle theme (dark/light/nord/dracula/…) |
| `e` | Toggle the Export menu (JSON/CSV/MD/HTML → `<name>-export.<fmt>`) |
| `f` | Toggle follow-latest on the timeline scrubber |
| `[` / `]` or `←` / `→` | Move timeline cursor (previous/next captured message) |
| `Home` / `End` | Jump to oldest/newest captured message |
| `?` | Keyboard-help overlay |

The TUI has a responsive two-pane layout: an info sidebar (video ID/URL, mode badge — including the detected `AUTO · <kind> → <mode>` result — totals for messages/users/likes/super chats/replies/memberships, a small activity bar chart, and live offline sentiment counts/average score) next to the scrolling message log, collapsing to a single column below ~100 columns wide. A timeline scrubber bar above the log tracks captured message positions (with notable markers for Super Chats/memberships/pinned comments) so you can pause follow mode and jump through the capture history. Batch captures show a horizontal strip of per-video status pills (`◌/●/✅/❌ <video_id> · <count>`) above the log in the same window.

### Windows desktop GUI

A dark-themed PyQt/PySide GUI is included for Windows users who prefer a window over the terminal:

```powershell
pip install -e ".[gui]"   # installs PySide6-Essentials (PyQt6 also works)
chatcap --gui             # or: chatcap-gui  /  python -m chatcap.gui
```

It provides a URL field with Start/Stop, mode selection (auto/live/comments), JSON or SQLite output with a file browser, append/resume and keyword/user filters, a live scrolling chat log with a follow-latest toggle and log search, watch mode (polls a channel/live URL and captures automatically when it goes live), one-click export to JSON/CSV/MD/HTML, loading existing captures, and an analytics panel with a message-timeline chart, sentiment distribution, top users/words, most-liked comments, and notable moments.

## Output format

Chatcap writes a JSON array, one object per message. Full samples are available in the [`Example/`](Example) folder.

**Live chat** (`Example/Youtube-Live-Chats.json`)

```json
{
  "user_id": "UCtuK2Kk2Ndfg-gZEdUTxjoA",
  "user_display_name": "@swag_lord_2000",
  "user_handle": "@swag_lord_2000",
  "datetime": "2026-11-02T14:34:36.410265",
  "timestamp": "3:34:51",
  "comment": "clutch rescue from Kyoko actually",
  "message_type": "text",
  "badges": ["Member (1 year)"],
  "message_id": "ChwKGkNQeWp5N2ZWNkpjREZSZktMUUFkYktjRDFR",
  "purchase_amount": "",
  "video_offset_ms": "12891410"
}
```

**Comments** (`Example/Youtube-VOD-Comments.json`) include extra fields:

```json
{
  "message_type": "comment",
  "like_count": 13,
  "is_reply": true,
  "parent_id": "UgwxryhN972yKFfFzc54AaABAg",
  "is_pinned": false,
  "is_favorited": true,
  "author_is_uploader": false,
  "author_thumbnail": "https://..."
}
```

### Message types

| `message_type` | Meaning |
|---|---|
| `text` | Regular live chat message |
| `super_chat` | Paid Super Chat (see `purchase_amount`) |
| `membership` | Membership event or milestone |
| `comment` | Regular video comment (top-level or reply) |

## Browser extension (Chrome / Edge) 🧩

🆕 **Fitur baru dari project ini:** extension sepenuhnya ada di folder
[`extension/`](extension/) — versi Phase 2 di mana engine scraping, analytics, dan export
dijalankan **native di browser** (tidak butuh Python).

Chatcap juga tersedia sebagai **side panel extension** di Chrome dan Edge. Sejak
Phase 2, extension ini **berjalan native di browser tanpa Python**: scraping Innertube,
analytics, dan export di-port ke JavaScript, dengan poller di *offscreen document*
agar capture tetap jalan saat panel ditutup.

```text
YouTube tab → Side Panel → Service Worker → Offscreen poller → youtubei/v1/*
                   ↑             │                  ↓
                   └──── relay ──┴──── IndexedDB → export JSON/CSV/MD/HTML
```

Langkah singkat:

```text
chrome://extensions → Developer mode → Load unpacked → pilih folder extension/
→ buka YouTube → klik ikon Chatcap → Start capture → pilih sesi → Export
```

Skema pesan identik dengan CLI, jadi `chatcap analyze file.json` tetap bisa dipakai
untuk hasil export. Panduan lengkap, arsitektur, dan troubleshooting ada di
[`extension/README.md`](extension/README.md). (Backend native messaging Phase 1
masih disimpan di `extension/native-host/` sebagai fallback opsional.)

## Watch mode (auto-capture when live)

Poll a channel/`@handle/live`/video URL and start capture automatically when it goes live:

```bash
chatcap watch "https://www.youtube.com/@CHANNEL/live" --db chats.db
chatcap watch "https://www.youtube.com/channel/UC.../live" --db chats.db --interval 30 --once
```

Watch mode reuses the normal capture pipeline (filters, DB/JSON output, resume/dedupe). Use `--db` for repeated sessions.

## Database commands (SQLite)

When you capture with `--db`, inspect or export the database with:

```bash
chatcap db list chats.db
chatcap db export chats.db -o export.json
chatcap db query chats.db "SELECT video_id, COUNT(*) AS n FROM messages GROUP BY video_id"
```

## Chat Analytics & Statistics

Analyze a saved chat file offline — no re-capture needed:

```bash
chatcap analyze my_live_chat.json
chatcap analyze my_live_chat.json --top 10 --bucket 5m
chatcap analyze my_comments.json --json analytics.json --markdown report.md
```

| Argument | Description | Default |
|---|---|---|
| `file` | Saved chat JSON (live chat or comments) | — |
| `--db` | Analyze a SQLite capture database instead of JSON | — |
| `--video-id` | Scope DB analysis to one video ID | — |
| `--top` | Top-N for ranked lists | `10` |
| `--bucket` | Timeline bucket: `60s`, `5m`, `1h`, `1d` | auto (per-minute <2h, 5-min 2–8h, hourly >8h) |
| `--moment-bucket` | Notable-moment window size | `30s` |
| `--moment-keyword` | Hype keyword for moment detection (repeatable) | built-in list |
| `-o`, `--json` | Also write machine-readable JSON | — |
| `--markdown` | Also write a Markdown report with ASCII charts | — |
| `--no-tables` | Suppress terminal tables (useful when writing files) | off |

**Metrics** (all implemented in the `chatcap/analytics/` subpackage):
- **Most Active Users** — raw message count per user (share %, handle, type split).
- **Most Repeated Words** — lowercase + punctuation/URL/mention-stripped tokens, EN stopwords & <3-char words dropped; emojis ranked separately.
- **Most Liked Comments** — by `like_count` when present; reports "no like data" for live chat (which has no likes) instead of faking it.
- **Message Frequency Timeline** — bucketed counts by `datetime` (fallback `video_offset_ms`), empty buckets as `0`.
- **Peak Chat Activity** — busiest bucket + top 3 peaks.
- **Notable Moments** — spike/super-chat/keyword-surge windows with top messages and a YouTube `?t=` jump marker.
- **User Participation Ranking** — composite score table (messages + share + likes + avg message length) with all components shown.

Outputs: Rich terminal tables, structured JSON, and a Markdown report with ASCII bar charts. Zero new dependencies — single-pass `Counter`-based aggregation that handles 10k–100k+ messages efficiently.

## How it works

```
chatcap/                          # Python package
├── cli.py                        # Argument parsing and entry points
├── analytics/                    # Offline JSON/SQLite analysis (focused subpackage)
│   ├── __init__.py               # Stable public API (re-exports)
│   ├── cli.py                    # `chatcap analyze` CLI
│   ├── core.py                   # Single-pass metric engine
│   ├── loading.py                # Defensive JSON/DB loading
│   ├── models.py                 # Result dataclasses
│   ├── moments.py                # Notable-moment (spike/hype) detection
│   ├── helpers.py                # Time / message-field helpers
│   ├── text.py                   # Tokenization
│   ├── rendering.py              # Tables, JSON, Markdown output
│   ├── constants.py              # Stopwords, regexes, buckets
│   └── __main__.py               # `python -m chatcap.analytics`
├── app.py                        # Textual TUI: status bar, log, keys, worker thread
├── batch.py                      # Batch processor for multiple URLs
├── batch_app.py                  # Textual TUI for batch mode
├── batch_messages.py             # Shared Textual messages
├── capture.py                    # Auto mode + one-hop live↔comments fallback
├── comments.py                   # Comment scraper built on yt-dlp
├── innertube_comments.py         # Native Innertube comment scraper (Shorts)
├── video_mode.py                 # Video-kind detection (live/replay/Shorts/...)
├── db.py                         # SQLite storage (WAL, dedupe, resume state)
├── db_cli.py                     # `chatcap db` list/export/query commands
├── downloader.py                 # yt-chat-downloader subclass: type/timestamp fixes
├── exporters.py                  # Privacy-aware CLI exporters (JSON/CSV/MD/HTML)
├── launcher.py                   # Launcher TUI
├── storage.py                    # Atomic JSON writer + resume-state sidecar
├── streaming.py                  # Live chat / replay polling loop (generator-based)
├── utils.py                      # Filter + deterministic per-user color palette
├── watch.py                      # Watch channel/live URL and auto-capture
├── worker_control.py             # Cooperative stop signal for the worker thread
├── __init__.py
└── __main__.py
```

- A background worker thread fetches data while the Textual UI renders it, so the interface stays responsive.
- Messages are persisted incrementally (atomic JSON or SQLite WAL). Capture state (continuation/offset) is saved so interrupted runs can resume.
- In comment mode, `yt-dlp`'s internal comment generator is wrapped so comments show up in the UI as they arrive instead of only at the very end.

## Project structure

```
chatcap/
├── chatcap/                    # Python package (see "How it works")
├── extension/                  # Chrome / Edge extension (browser-native engine)
│   ├── src/core/               # Shared engine modules; parse.js / analytics.js are barrels
│   ├── src/background/         # CaptureEngine
│   ├── src/storage/            # IndexedDB layer
│   ├── sidepanel/              # Panel entry + focused UI helpers
│   ├── background/             # MV3 service worker
│   ├── offscreen/, options/, report/, content/, rules/, icons/
│   ├── native-host/            # Optional legacy Phase 1 fallback (Python)
│   ├── tests/                  # Node tests (*.test.js)
│   ├── tools/                  # Smoke scripts
│   └── manifest.json
├── tests/                      # Python tests (pytest)
├── Example/                    # Sample JSON output
│   ├── Youtube-Live-Chats.json
│   └── Youtube-VOD-Comments.json
├── main.py                     # Compatibility entry point
├── pyproject.toml              # Packaging + Python tooling config
├── requirements.txt
├── CONTRIBUTING.md             # Standards, layout and commands
├── .editorconfig
├── LICENSE
└── README.md
```

## Development

Standards, layout and commands are documented in [CONTRIBUTING.md](CONTRIBUTING.md).
Quick check:

```bash
# Python — from the repository root
pip install -e ".[dev]"
ruff check . && black --check . && python -m pytest tests -q

# JavaScript — from extension/
cd extension
npm install
npm run check    # prettier --check + eslint + node --test
npm run format   # auto-format
```

## Troubleshooting

| Problem | Likely cause / fix |
|---|---|
| `No live-chat continuation found` | The video has no live chat or replay chat. Try `--comment` instead. |
| `No comments found — they may be disabled` | The uploader disabled comments, or YouTube blocked the request. |
| Comment mode stops early | `yt-dlp` hit an error mid-way. Chatcap keeps what it collected; update with `pip install -U yt-dlp` and retry. |
| `Unable to download API page: HTTP Error 403` | YouTube rejected `yt-dlp`'s call to the Innertube `next` API (the internal endpoint the web client uses for paging) — bot check, login-required video, rate/IP reputation, or a missing JavaScript runtime for yt-dlp's challenge solver. Chatcap automatically rescues with its native Innertube client (also after a partial yt-dlp capture, skipping duplicates); if that also fails, update with `pip install -U yt-dlp yt-chat-downloader`, retry later or on another network, and avoid hammering YouTube with repeated captures. |
| Extraction errors after a YouTube change | Update the scraping libraries: `pip install -U yt-dlp yt-chat-downloader`. |

## Disclaimer

Chatcap relies on unofficial scraping of public YouTube pages and may break if YouTube changes its internals. Use it responsibly and in line with [YouTube's Terms of Service](https://www.youtube.com/t/terms) and applicable privacy laws. Captured data contains public usernames and messages, so handle and share it with care.

## Contributing

Issues and pull requests are welcome. To get started:

```bash
git clone https://github.com/faridhafizh/chatcap.git
cd chatcap
pip install -e .
```

Please keep changes focused, and describe how you tested them in your pull request.

## License

Released under the [MIT License](LICENSE). © 2026 Muhammad Farid Hafizh.
