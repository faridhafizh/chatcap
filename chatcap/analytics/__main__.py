"""Support ``python -m chatcap.analytics``."""

from .cli import analyze_main

if __name__ == "__main__":
    raise SystemExit(analyze_main())
