"""Persistence helpers for alpha candidates."""

from __future__ import annotations

from pathlib import Path

import pandas as pd


class AlphaRepository:
    """Persist alpha candidate datasets to disk."""

    def __init__(self, root_dir: str | Path | None = None) -> None:
        self.root_dir = Path(root_dir or "data/models")
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def save(self, dataframe: pd.DataFrame, name: str, *, version: str | None = None) -> Path:
        """Persist an alpha dataframe to parquet."""

        version_suffix = version or "v1"
        path = self.root_dir / f"{name}_{version_suffix}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        dataframe.to_parquet(path, index=False)
        return path

    def load(self, name: str, *, version: str | None = None) -> pd.DataFrame:
        """Load a persisted alpha dataframe."""

        version_suffix = version or "v1"
        path = self.root_dir / f"{name}_{version_suffix}.parquet"
        if not path.exists():
            raise FileNotFoundError(path)
        return pd.read_parquet(path)
