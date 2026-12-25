import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def save_json_atomic(messages, path: str, *, indent: int | None = 2) -> None:
    """Write JSON via a temp file so a crash/quit can't leave a half-written file.

    ``messages`` may be any iterable; entries are serialized one at a time
    instead of building the whole document in memory. Periodic saves during
    capture pass ``indent=None``: pretty-printing the whole buffer every
    second is several times slower than compact output and grows
    quadratically over a long session.
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if isinstance(messages, list):
                # Fast path: one-shot C encoding + a single write. Dumping
                # straight to a file is ~5x slower (per-token write calls);
                # the transient string costs roughly one file-size of RAM,
                # which is acceptable next to the in-memory message list.
                f.write(json.dumps(messages, indent=indent, ensure_ascii=False))
                f.write("\n")
                return
            f.write("[")
            count = 0
            pad = " " * indent if indent else ""
            for msg in messages:
                if indent is None:
                    chunk = json.dumps(msg, ensure_ascii=False)
                    f.write(", " if count else "")
                else:
                    chunk = json.dumps(msg, ensure_ascii=False, indent=indent).replace(
                        "\n", "\n" + pad
                    )
                    f.write(",\n" + pad if count else "\n" + pad)
                f.write(chunk)
                count += 1
            f.write("\n]\n" if indent else "]\n") if count else f.write("]\n")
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
