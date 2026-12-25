"""Offline, privacy-aware message exporters shared by the CLI."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

CSV_COLUMNS = [
    "datetime",
    "timestamp",
    "user_display_name",
    "user_handle",
    "user_id",
    "message_type",
    "comment",
    "like_count",
    "is_reply",
    "parent_id",
    "is_pinned",
    "author_is_uploader",
    "purchase_amount",
    "badges",
    "message_id",
    "video_offset_ms",
    "datetime_estimated",
    "relative_time",
]

_REDACT_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|https?://\S+|www\.\S+")
_MENTION_RE = re.compile(r"@[\w_]+")


def iter_anonymized(
    messages: Iterable[dict],
    salt: str = "chatcap",
    scrub_text: bool = True,
) -> Iterator[dict]:
    """Yield anonymized copies of ``messages`` one at a time (streaming)."""
    identities: dict[str, int] = {}

    for message in messages:
        key = str(
            message.get("user_id")
            or message.get("user_handle")
            or message.get("user_display_name")
            or "unknown"
        )
        identities.setdefault(key, len(identities) + 1)

        copy = dict(
            message,
            user_display_name=f"User {identities[key]}",
            user_handle="",
            author_thumbnail="",
        )
        copy["user_id"] = (
            hashlib.sha256(f"{salt}:{key}".encode()).hexdigest()
            if key != "unknown"
            else ""
        )

        if scrub_text:
            text = str(copy.get("comment") or copy.get("message") or "")
            text = _REDACT_RE.sub("[redacted]", text)
            copy["comment"] = _MENTION_RE.sub("[mention]", text)

        yield copy


def anonymize_messages(
    messages: Iterable[dict],
    salt: str = "chatcap",
    scrub_text: bool = True,
) -> list[dict]:
    """Replace real identities with stable pseudonyms and scrub contact data."""
    return list(iter_anonymized(messages, salt=salt, scrub_text=scrub_text))


def _export_csv(messages: Iterable[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for msg in messages:
            row = {
                key: (
                    ", ".join(msg[key])
                    if isinstance(msg.get(key), list)
                    else msg.get(key, "")
                )
                for key in CSV_COLUMNS
            }
            writer.writerow(row)


def _export_markdown(messages: Iterable[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as fh:
        fh.write(
            "# Chatcap messages\n\n| Time | User | Type | Message |\n|---|---|---|---|\n"
        )
        for msg in messages:
            text = str(msg.get("comment") or msg.get("message") or "")
            text = text.replace("|", "\\|")
            when = msg.get("timestamp") or msg.get("datetime", "")
            user = msg.get("user_display_name", "")
            kind = msg.get("message_type", "text")
            fh.write(f"| {when} | {user} | {kind} | {text} |\n")


def _export_html(messages: Iterable[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as fh:
        fh.write(
            "<!doctype html><meta charset=utf-8><title>Chatcap export</title>"
            "<style>body{font:14px system-ui;margin:2rem}"
            "table{border-collapse:collapse;width:100%}"
            "td,th{padding:.4rem;border-bottom:1px solid #ddd;text-align:left}"
            "</style><h1>Chatcap messages</h1>"
            "<table><tr><th>Time</th><th>User</th><th>Type</th>"
            "<th>Message</th></tr>"
        )
        for msg in messages:
            when = html.escape(str(msg.get("timestamp") or msg.get("datetime") or ""))
            user = html.escape(str(msg.get("user_display_name") or ""))
            kind = html.escape(str(msg.get("message_type") or "text"))
            text = html.escape(str(msg.get("comment") or msg.get("message") or ""))
            fh.write(
                f"<tr><td>{when}</td><td>{user}</td>"
                f"<td>{kind}</td><td>{text}</td></tr>"
            )
        fh.write("</table>")


def _export_json(messages: Iterable[dict], path: Path) -> None:
    """Write a JSON array; streams per item unless given a list (C fast path)."""
    with path.open("w", encoding="utf-8") as fh:
        if isinstance(messages, list):
            json.dump(messages, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            return
        fh.write("[")
        count = 0
        for msg in messages:
            chunk = json.dumps(msg, ensure_ascii=False, indent=2).replace("\n", "\n  ")
            fh.write(",\n  " if count else "\n  ")
            fh.write(chunk)
            count += 1
        fh.write("\n]\n" if count else "]\n")


def export_messages(messages: Iterable[dict], path: str | Path, fmt: str) -> Path:
    """Write ``messages`` (any iterable) to ``path`` in the requested format."""
    path = Path(path)

    if fmt == "json":
        _export_json(messages, path)
    elif fmt == "csv":
        _export_csv(messages, path)
    elif fmt == "md":
        _export_markdown(messages, path)
    elif fmt == "html":
        _export_html(messages, path)
    else:
        raise ValueError(f"Unsupported export format: {fmt}")

    return path
