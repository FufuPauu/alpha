"""Common platform utilities for the Finding Alphas project.

This module centralizes small reusable helpers shared across packages,
including safe path handling, timestamp normalization, and string utilities.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def ensure_directory(path: str | Path) -> Path:
    """Create a directory and return its resolved path."""

    resolved_path = Path(path).expanduser().resolve()
    resolved_path.mkdir(parents=True, exist_ok=True)
    return resolved_path


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(timezone.utc)


def normalize_identifier(value: str) -> str:
    """Normalize a user-facing identifier into a safe slug-like form."""

    return "-".join(part for part in value.strip().lower().replace("/", "-").split() if part)


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge dictionaries without losing nested values."""

    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
