import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def save_json_atomic(messages: list[dict], path: str) -> None:
    """Write JSON via a temp file so a crash/quit can't leave a half-written file."""
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(messages, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def state_path_for(output_path: str) -> str:
    """Sidecar path used to persist resume state next to a JSON output."""
    return str(Path(output_path).with_suffix("")) + ".state.json"


def load_resume_state(output_path: str) -> dict[str, Any] | None:
    path = Path(state_path_for(output_path))
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def save_resume_state(output_path: str, state: dict[str, Any]) -> None:
    path = state_path_for(output_path)
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
