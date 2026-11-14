"""Utilities package.

This package contains reusable helpers and shared building blocks for the
platform.
"""

from __future__ import annotations

from .platform import deep_merge, ensure_directory, normalize_identifier, utc_now

__all__ = ["deep_merge", "ensure_directory", "normalize_identifier", "utc_now"]
