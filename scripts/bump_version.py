#!/usr/bin/env python3
"""Bump the Chatcap version in every tracked location.

The single source of truth is ``chatcap/__init__.py`` (``__version__``), read
by ``pyproject.toml`` at build time. The browser extension carries its own
copy in ``package.json`` and ``manifest.json``, and the README badge shows
the version too — this script keeps them all in sync.

Usage:
    python scripts/bump_version.py 0.4.0
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


def _replace_once(path: Path, pattern: re.Pattern[str], replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    new_text, count = pattern.subn(replacement, text, count=1)
    if count != 1:
        raise SystemExit(f"error: pattern not found in {path.relative_to(ROOT)}")
    path.write_text(new_text, encoding="utf-8")
    print(f"updated {path.relative_to(ROOT)}")


def bump(version: str) -> None:
    if not SEMVER_RE.match(version):
        raise SystemExit(f"error: {version!r} is not a valid X.Y.Z version")

    _replace_once(
        ROOT / "chatcap" / "__init__.py",
        re.compile(r'__version__\s*=\s*"[^"]+"'),
        f'__version__ = "{version}"',
    )
    _replace_once(
        ROOT / "extension" / "package.json",
        re.compile(r'("version"\s*:\s*")[^"]+(")'),
        rf"\g<1>{version}\g<2>",
    )
    _replace_once(
        ROOT / "extension" / "manifest.json",
        re.compile(r'("version"\s*:\s*")[^"]+(")'),
        rf"\g<1>{version}\g<2>",
    )
    _replace_once(
        ROOT / "README.md",
        re.compile(r"(badge/version-)[0-9]+\.[0-9]+\.[0-9]+(-blue)"),
        rf"\g<1>{version}\g<2>",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version", help="new version, e.g. 0.4.0")
    args = parser.parse_args()
    bump(args.version)


if __name__ == "__main__":
    sys.exit(main())
