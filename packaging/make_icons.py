#!/usr/bin/env python3
"""Generate installer icons from the browser extension icon (needs Pillow).

Run once after changing the source icon and commit the generated files:

    uv run --with pillow python packaging/make_icons.py

Outputs:
    packaging/windows/chatcap.ico   multi-size Windows icon (Inno Setup)
    packaging/linux/chatcap.png     hicolor 128x128 icon for the .deb
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "extension" / "icons" / "icon128.png"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128)]


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(f"error: source icon not found: {SOURCE}")
    image = Image.open(SOURCE).convert("RGBA")

    windows_icon = ROOT / "packaging" / "windows" / "chatcap.ico"
    windows_icon.parent.mkdir(parents=True, exist_ok=True)
    image.save(windows_icon, format="ICO", sizes=ICO_SIZES)

    linux_icon = ROOT / "packaging" / "linux" / "chatcap.png"
    linux_icon.parent.mkdir(parents=True, exist_ok=True)
    image.save(linux_icon, format="PNG")

    print(f"wrote {windows_icon.relative_to(ROOT)} and {linux_icon.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
