"""Backwards-compatible alias for :mod:`legacy_exporters`.

The real implementation lives in ``legacy_exporters.py`` so it cannot be
confused with the package-level ``chatcap.exporters`` module (different CSV
schema). Keep this alias for legacy hosts that still import ``exporters``.
"""

from legacy_exporters import CSV_COLUMNS, _cell, write_csv, write_html  # noqa: F401
