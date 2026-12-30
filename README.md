<div align="center">

# 💬 Chatcap

**Capture YouTube live chat and comments from your terminal — in real time, saved as clean JSON.**

[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![TUI](https://img.shields.io/badge/UI-Textual-8A2BE2)](https://github.com/Textualize/textual)
[![Version](https://img.shields.io/badge/version-0.4.0-blue)](pyproject.toml)

[Install](#-installation) · [Features](#-features) · [Quick start](#-quick-start) · [Usage](#-usage) · [Updating](#-updating--maintenance) · [Analytics](#-chat-analytics) · [Browser extension](#-browser-extension) · [Contributing](#-contributing)

<!-- Add a demo GIF or screenshot here, e.g.:
<img src="docs/demo.gif" alt="Chatcap terminal UI" width="800">
-->

</div>

---

## 📖 Overview

**Chatcap** is a lightweight tool with a live terminal UI for capturing YouTube **live chat** and **video comments**. Give it a video URL and it will:

- **stream** chat messages to a colorful, scrollable terminal view as they arrive,
- **save** everything continuously to a structured JSON (or SQLite) file, and
- **exit cleanly** without ever leaving you with a corrupted output file.

It works with live streams, stream replays (VODs), Shorts, and regular comment sections, including replies.

## ✨ Features

| | Feature | Description |
|---|---|---|
| 🔴 | **Live chat streaming** | Messages appear in real time, respecting YouTube's suggested poll delay. |
| ⏪ | **Replay support** | Automatically detects live vs. replay and walks the full chat history of ended streams. |
| 💬 | **Full comment scraping** | `--comment` fetches all top-level comments *and* replies via `yt-dlp`. |
| 💎 | **Rich message types** | Super Chats and memberships are detected and highlighted separately from plain text. |
| 🖥️ | **Interactive TUI** | Built with [Textual](https://github.com/Textualize/textual) and [Rich](https://github.com/Textualize/rich): per-user colors, live status bar, rolling log. |
| 🪟 | **Desktop GUI** | Optional PySide6/PyQt6 window with the same pipeline, export, watch mode and analytics. |
| 💾 | **Crash-safe saving** | Atomic writes (temp file + replace), throttled to ~1/sec and force-saved on exit. |
| ⏱️ | **Stream-relative timestamps** | Elapsed stream time (`H:MM:SS`) plus a `video_offset_ms` value. |
| 🔁 | **Resilient polling** | Exponential backoff, de-duplication by message ID, continuation-token refresh and re-sync after network hiccups. |
| 🧭 | **Timeline scrubber** | Jump through captured messages, with markers for Super Chats and memberships. |
| 🧠 | **Offline sentiment** | Every message is classified `POSITIVE` / `NEGATIVE` / `NEUTRAL` in real time (Indonesian + English). |
| 📊 | **Analytics** | Top users, repeated words, peak activity, notable moments and more from saved captures. |

## 📥 Installation

**No cloning, no build tools, no admin rights.** Run one line, restart your terminal, and `chatcap` is on your `PATH`. The installer sets up a managed Python 3.12 with uv and includes the desktop GUI.

### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/faridhafizh/chatcap/main/install.ps1 | iex
```

### Linux (bash)

```bash
curl -fsSL https://raw.githubusercontent.com/faridhafizh/chatcap/main/install.sh | bash
```

Verify with `chatcap --version`.

<details>
<summary><b>Install options, offline packages and mirrors</b></summary>

<br>

| Option | Windows (`install.ps1`) | Linux (`install.sh` env) |
|---|---|---|
| Latest release (default; falls back to `main` before the first release) | — | — |
| Track the `main` branch | `-Edge` | `CHATCAP_EDGE=1` |
| Pin a tag or branch | `-Version v0.4.0` | `CHATCAP_VERSION=v0.4.0` |
| Skip the desktop GUI (smaller install) | `-NoGui` | `CHATCAP_NO_GUI=1` |
| Python version (default `3.12`) | `-PythonVersion 3.13` | `CHATCAP_PYTHON=3.13` |

Passing options to the PowerShell one-liner needs a downloaded script:

```powershell
irm https://raw.githubusercontent.com/faridhafizh/chatcap/main/install.ps1 -OutFile install.ps1
.\install.ps1 -Edge
```

On Linux the environment variables can be set directly on the one-liner:

```bash
curl -fsSL https://raw.githubusercontent.com/faridhafizh/chatcap/main/install.sh | CHATCAP_EDGE=1 bash
```

**Offline / native packages** (no Python, uv or network needed at install time) are attached to every [GitHub Release](https://github.com/faridhafizh/chatcap/releases):

- `Chatcap-Setup-<version>.exe` — Windows wizard, per-user (no UAC). It is unsigned, so SmartScreen may show *Unknown publisher* — click **More info → Run anyway**.
- `chatcap_<version>_amd64.deb` — Debian/Ubuntu: `sudo apt install ./chatcap_0.4.0_amd64.deb`

**Blocked `raw.githubusercontent.com`?** Use the jsDelivr mirror:

```powershell
irm https://cdn.jsdelivr.net/gh/faridhafizh/chatcap@main/install.ps1 | iex
```

```bash
curl -fsSL https://cdn.jsdelivr.net/gh/faridhafizh/chatcap@main/install.sh | bash
```

</details>

## 🚀 Quick start

```bash
chatcap "https://www.youtube.com/watch?v=VIDEO_ID"
```

> Equivalent ways to run it: `python -m chatcap <URL>` or `python main.py <URL>`.

<details>
<summary><b>Install from source (developers)</b></summary>

<br>

**Requirements:** Python **3.10+**. Dependencies (`textual`, `rich`, `yt-dlp`, `yt-chat-downloader`, `python-dateutil`) are installed automatically.

```bash
git clone https://github.com/faridhafizh/chatcap.git
cd chatcap

# (recommended) create a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -e .
```

</details>

## 🛠️ Usage

```text
chatcap <VIDEO_URL> [--comment] [-o OUTPUT]
```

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
| `-b`, `--batch` | File containing URLs (one per line, `#` comments ignored) | — |
| `--comment`, `--comments` | Scrape regular comments (including replies) instead of live chat | off |
| `--mode` | `auto` (detect video type), `live`, or `comments` | `auto` |
| `--no-fallback` | Disable the automatic live ↔ comments fallback | off |
| `-o`, `--output` | Output JSON file path | `my_live_chat.json` / `my_comments.json` |
| `--db` | Write to a SQLite database instead of JSON (recommended for long or repeated captures) | — |
| `-a`, `--append` | Append to existing JSON output and resume from saved state when available | off |
| `--keyword` | Filter by keyword (repeatable, case-insensitive substring) | — |
| `--user` | Filter by user name/id (repeatable, case-insensitive substring) | — |
| `-w`, `--workers` | Max parallel workers for batch mode | auto |

<details>
<summary><b>Auto mode, Shorts and resuming</b></summary>

<br>

- **Auto mode & Shorts:** with the default `--mode auto`, Chatcap inspects the video first (live now / replay / upcoming premiere / Shorts / regular) and picks live chat when a chat continuation exists, otherwise comments. If the chosen mode turns out to be unavailable it falls back **once** to the other mode (e.g. a Shorts URL goes straight to comments) unless `--no-fallback` is given. Shorts comments are scraped with a native Innertube `youtubei/v1/next` client (newest-first, reply threads included) and tagged with `"is_shorts": true`; `yt-dlp` remains as a fallback scraper.
- **Resuming:** SQLite captures are deduplicated by `message_id` and store the full original message (`raw_json`) for round-tripping. For JSON captures, use `--append` to continue after an interruption — Chatcap saves a `.state.json` sidecar with the continuation state.

</details>

<details>
<summary><b>Comment sentiment (offline ML)</b></summary>

<br>

Every captured message with text is classified in real time as `POSITIVE` / `NEGATIVE` / `NEUTRAL` with a compound score in `[-1, 1]`, stored as a `_sentiment` field (so JSON/DB exports carry it). The TUI sidebar shows live label counts, an average score and a small bar chart.

Classification runs fully offline via `chatcap/sentiment.py`. A built-in Indonesian + English lexicon (phrase matching, negation flipping such as *tidak bagus* / *not good*, emoji counts) needs no extra dependency. For stronger English nuance, install the optional VADER engine:

```bash
pip install -e ".[ml]"     # pure Python, ~125 kB wheel, no model files
```

When present, VADER's score is ensembled 50/50 with the lexicon, which also keeps Indonesian comments scoring correctly. Force an engine with `CHATCAP_SENTIMENT_ENGINE=lexicon|vader|hybrid`.

</details>

### ⌨️ Keyboard shortcuts

| Key | Action |
|---|---|
| `q` / `Ctrl+C` | Quit (data is saved before exit) |
| `c` | Clear the on-screen log (messages keep being saved) |
| `h` | Show/hide the info sidebar (auto-hides on narrow terminals) |
| `t` | Cycle theme (dark / light / nord / dracula / …) |
| `e` | Toggle the Export menu (JSON / CSV / MD / HTML → `<name>-export.<fmt>`) |
| `f` | Toggle follow-latest on the timeline scrubber |
| `[` `]` or `←` `→` | Move timeline cursor (previous / next captured message) |
| `Home` / `End` | Jump to oldest / newest captured message |
| `?` | Keyboard-help overlay |

The TUI uses a responsive two-pane layout: an info sidebar (video ID/URL, mode badge, totals for messages/users/likes/super chats/replies/memberships, an activity chart and live sentiment) next to the scrolling message log, collapsing to a single column below ~100 columns. A timeline scrubber above the log tracks captured positions so you can pause follow mode and jump through history. Batch captures show a strip of per-video status pills (`◌ / ● / ✅ / ❌ <video_id> · <count>`) in the same window.

### 🪟 Desktop GUI

A dark-themed PySide6/PyQt6 GUI is available for those who prefer a window over the terminal. The Windows/Linux installers and native packages already include it:

```bash
chatcap --gui              # or: chatcap-gui  /  python -m chatcap.gui
```

<sub>Source installs only: `pip install -e ".[gui]"` adds PySide6-Essentials (PyQt6 also works).</sub>

It offers Start/Stop controls, mode selection, JSON or SQLite output, append/resume, keyword and user filters, a live chat log with search, **watch mode**, one-click export (JSON/CSV/MD/HTML), loading existing captures, and an analytics panel (timeline chart, sentiment distribution, top users/words, most-liked comments, notable moments).

## 👀 Watch mode

Poll a channel, `@handle/live` or video URL and start capturing automatically when it goes live:

```bash
chatcap watch "https://www.youtube.com/@CHANNEL/live" --db chats.db
chatcap watch "https://www.youtube.com/channel/UC.../live" --db chats.db --interval 30 --once
```

Watch mode reuses the normal capture pipeline (filters, DB/JSON output, resume and dedupe). Use `--db` for repeated sessions.

## 🗄️ Database commands

When you capture with `--db`, inspect or export the database with:

```bash
chatcap db list chats.db
chatcap db export chats.db -o export.json
chatcap db query chats.db "SELECT video_id, COUNT(*) AS n FROM messages GROUP BY video_id"
```

## 📊 Chat analytics

Analyze a saved capture offline — no re-capture needed:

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
| `--bucket` | Timeline bucket: `60s`, `5m`, `1h`, `1d` | auto (per-minute < 2h, 5-min 2–8h, hourly > 8h) |
| `--moment-bucket` | Notable-moment window size | `30s` |
| `--moment-keyword` | Hype keyword for moment detection (repeatable) | built-in list |
| `-o`, `--json` | Also write machine-readable JSON | — |
| `--markdown` | Also write a Markdown report with ASCII charts | — |
| `--no-tables` | Suppress terminal tables (useful when writing files) | off |

**Metrics** (implemented in the `chatcap/analytics/` subpackage):

- **Most Active Users** — message count per user (share %, handle, type split)
- **Most Repeated Words** — normalized tokens with stopwords removed; emojis ranked separately
- **Most Liked Comments** — by `like_count`; reports "no like data" for live chat instead of faking it
- **Message Frequency Timeline** — bucketed counts, empty buckets as `0`
- **Peak Chat Activity** — busiest bucket plus the top 3 peaks
- **Notable Moments** — spike / Super Chat / keyword-surge windows with a YouTube `?t=` jump marker
- **User Participation Ranking** — composite score (messages, share, likes, average length)

Output is available as Rich terminal tables, structured JSON, and a Markdown report with ASCII bar charts. No extra dependencies: single-pass `Counter`-based aggregation handles 10k–100k+ messages efficiently.

## 🧩 Browser extension

Chatcap is also available as a **side panel extension for Chrome and Edge**, living in [`extension/`](extension). It runs **natively in the browser with no Python required**: Innertube scraping, analytics and export are ported to JavaScript, and the poller runs in an *offscreen document* so capture continues while the panel is closed.

```text
YouTube tab → Side Panel → Service Worker → Offscreen poller → youtubei/v1/*
                   ↑             │                  ↓
                   └──── relay ──┴──── IndexedDB → export JSON/CSV/MD/HTML
```

**Install (unpacked):**

1. Open `chrome://extensions` and enable **Developer mode**
2. Click **Load unpacked** and select the `extension/` folder
3. Open a YouTube video, click the Chatcap icon, then **Start capture** → choose a session → **Export**

The message schema is identical to the CLI, so `chatcap analyze file.json` works on extension exports too. See [`extension/README.md`](extension/README.md) for the full guide, architecture and troubleshooting. The Phase 1 native-messaging backend is kept in `extension/native-host/` as an optional fallback.

## 🧾 Output format

Chatcap writes a JSON array with one object per message. Full samples are in the [`Example/`](Example) folder.

**Live chat** — `Example/Youtube-Live-Chats.json`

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

**Comments** — `Example/Youtube-VOD-Comments.json` — add these fields:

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

| `message_type` | Meaning |
|---|---|
| `text` | Regular live chat message |
| `super_chat` | Paid Super Chat (see `purchase_amount`) |
| `membership` | Membership event or milestone |
| `comment` | Regular video comment (top-level or reply) |

## 🏗️ Architecture

A background worker thread fetches data while the Textual UI renders it, so the interface stays responsive. Messages are persisted incrementally (atomic JSON or SQLite WAL), and capture state (continuation/offset) is saved so interrupted runs can resume. In comment mode, `yt-dlp`'s internal comment generator is wrapped so comments appear in the UI as they arrive rather than at the very end.

<details>
<summary><b>Python package layout</b></summary>

```text
chatcap/
├── cli.py                  # Argument parsing and entry points
├── analytics/              # Offline JSON/SQLite analysis
│   ├── core.py             #   Single-pass metric engine
│   ├── loading.py          #   Defensive JSON/DB loading
│   ├── moments.py          #   Notable-moment (spike/hype) detection
│   ├── rendering.py        #   Tables, JSON, Markdown output
│   └── …                   #   models, helpers, text, constants, cli
├── app.py                  # Textual TUI: status bar, log, keys, worker thread
├── batch.py                # Batch processor for multiple URLs
├── batch_app.py            # Textual TUI for batch mode
├── capture.py              # Auto mode + one-hop live ↔ comments fallback
├── comments.py             # Comment scraper built on yt-dlp
├── innertube_comments.py   # Native Innertube comment scraper (Shorts)
├── video_mode.py           # Video-kind detection (live/replay/Shorts/…)
├── streaming.py            # Live chat / replay polling loop (generator-based)
├── downloader.py           # yt-chat-downloader subclass: type/timestamp fixes
├── storage.py              # Atomic JSON writer + resume-state sidecar
├── db.py / db_cli.py       # SQLite storage and `chatcap db` commands
├── exporters.py            # Privacy-aware exporters (JSON/CSV/MD/HTML)
├── watch.py                # Watch a channel/live URL and auto-capture
├── launcher.py             # Launcher TUI
├── worker_control.py       # Cooperative stop signal for the worker thread
└── utils.py                # Filters + deterministic per-user color palette
```

</details>

<details>
<summary><b>Repository structure</b></summary>

```text
chatcap/
├── chatcap/                # Python package
│   └── lifecycle/          #   update / uninstall / doctor / extension helpers
├── extension/              # Chrome / Edge extension (browser-native engine)
│   ├── src/                #   core engine, CaptureEngine, IndexedDB layer
│   ├── sidepanel/          #   Panel entry + UI helpers
│   ├── background/         #   MV3 service worker
│   ├── native-host/        #   Optional legacy Phase 1 fallback (Python)
│   ├── tests/              #   Node tests (*.test.js)
│   └── manifest.json
├── tests/                  # Python tests (pytest)
├── Example/                # Sample JSON output
├── packaging/              # Native package staging (Inno Setup .iss, .deb builder)
├── scripts/                # Developer utilities (bump_version.py)
├── .github/workflows/      # CI + tag-triggered release builds
├── install.ps1             # One-line Windows installer (uv-based)
├── install.sh              # One-line Linux installer (uv-based)
├── main.py                 # Compatibility entry point
├── pyproject.toml          # Packaging + tooling config
├── requirements.txt
├── CONTRIBUTING.md
├── LICENSE
└── README.md
```

</details>

## 🧑‍💻 Development

Standards, layout and commands are documented in [CONTRIBUTING.md](CONTRIBUTING.md). Quick check:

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

## 🔄 Updating & maintenance

| Command | What it does |
|---|---|
| `chatcap --version` / `chatcap version` | Print the installed version. |
| `chatcap update` | Update to the latest release (also refreshes `yt-dlp` / `yt-chat-downloader`). Flags: `--check` (report only; exit code `2` when an update is available), `--edge` (track `main`), `--version v0.4.0` (pin a ref), `--yt-dlp-only`, `--yes` (silent Setup.exe install). |
| `chatcap doctor` | Show versions, install method, receipt, PATH shim, uv/ffmpeg, GUI health and the latest release check. Add `--offline` to skip the network check. Include its output in bug reports. |
| `chatcap extension` | Locate the browser extension and print the Load-unpacked steps; downloads a managed copy for uv installs. Flags: `--path`, `--open`, `--update`. |
| `chatcap uninstall` | Remove the managed installation. Script installs prompt about the managed extension and optionally let you select capture files to delete. `--yes` skips prompts and keeps captures. `--purge` removes the managed extension. Uninstall logs are retained. |

`chatcap update` is method-aware: uv-script installs, `Setup.exe` installs and `.deb` installs each update through their own channel.

- **uv script installs:** the update runs in the background after `chatcap update` exits (Windows locks the running interpreter) and logs to `%LOCALAPPDATA%\chatcap\update.log` (`~/.config/chatcap/update.log` on Linux). Reopen your terminal and run `chatcap --version` after a few seconds.
- **Setup.exe installs:** downloads the new installer, verifies its SHA-256, and launches it.
- **.deb installs:** downloads the new package, verifies its SHA-256, and runs `sudo apt install`.

Because YouTube changes often, run `chatcap update --yt-dlp-only` whenever extraction starts failing.

## 🩺 Troubleshooting

| Problem | Likely cause / fix |
|---|---|
| Something looks broken | Run `chatcap doctor` and include its output in your issue. |
| `chatcap` is not recognized right after install | Restart your terminal so the new `PATH` entry is loaded; on Linux also check `~/.local/bin` (`uv tool update-shell`). |
| Windows SmartScreen warns about Setup.exe | The installer is unsigned. Click **More info → Run anyway**, or use the uv installer script instead. |
| `chatcap --gui` fails on Linux with a Qt/xcb error | Install the Qt runtime: `sudo apt install libgl1 libegl1 libxkbcommon0 libdbus-1-3 libfontconfig1 libglib2.0-0 libxcb-cursor0 libx11-xcb1 libxcb1 libxi6 libxrender1 libxrandr2 libxfixes3` (the `.deb` declares these dependencies). |
| Installer can't reach GitHub | Use the jsDelivr mirror from [Installation](#-installation) or download the offline Setup.exe / .deb from Releases. |
| `No live-chat continuation found` | The video has no live or replay chat. Try `--comment` instead. |
| `No comments found — they may be disabled` | The uploader disabled comments, or YouTube blocked the request. |
| Comment mode stops early | `yt-dlp` hit an error mid-way. Chatcap keeps what it collected; run `chatcap update --yt-dlp-only` and retry. |
| `Unable to download API page: HTTP Error 403` | YouTube rejected `yt-dlp`'s call to the Innertube `next` API (bot check, login-required video, IP reputation, or missing JS runtime). Chatcap automatically falls back to its native Innertube client, skipping duplicates. If that also fails, run `chatcap update --yt-dlp-only`, retry later or on another network, and avoid repeated captures in quick succession. |
| Extraction errors after a YouTube change | Update the scraping libraries: `chatcap update --yt-dlp-only` (source installs: `pip install -U yt-dlp yt-chat-downloader`). |

## ⚠️ Disclaimer

Chatcap relies on unofficial scraping of public YouTube pages and may break if YouTube changes its internals. Use it responsibly and in line with [YouTube's Terms of Service](https://www.youtube.com/t/terms) and applicable privacy laws. Captured data contains public usernames and messages — handle and share it with care.

## 🤝 Contributing

Issues and pull requests are welcome! Please keep changes focused and describe how you tested them. See [CONTRIBUTING.md](CONTRIBUTING.md) to get started.

## 📄 License

Released under the [MIT License](LICENSE). © 2026 faridhafizh.
