"""Chatcap: capture YouTube live chat and comments."""

# Single source of truth for the version. pyproject.toml reads this through
# setuptools dynamic versioning, and the release workflow checks that the
# git tag matches it. Keep this module free of heavy imports so
# ``chatcap --version`` works even when a dependency is broken.
__version__ = "0.4.0"
