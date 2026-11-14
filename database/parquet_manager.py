"""Parquet persistence helpers for the research platform."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd


class ParquetManager:
    """Manage Parquet-backed datasets and snapshots."""

    def __init__(self, root_dir: str | Path | None = None) -> None:
        self.root_dir = Path(root_dir or "data/processed")
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def save(self, dataframe: pd.DataFrame, name: str, *, version: str | None = None) -> Path:
        """Persist a dataframe as a Parquet file."""

        version_suffix = version or "v1"
        output_path = self.root_dir / f"{name}_{version_suffix}.parquet"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        dataframe.to_parquet(output_path, index=False)
        return output_path

    def load(self, name: str, *, version: str | None = None) -> pd.DataFrame:
        """Load a parquet dataset from disk."""

        version_suffix = version or "v1"
        path = self.root_dir / f"{name}_{version_suffix}.parquet"
        if not path.exists():
            raise FileNotFoundError(path)
        return pd.read_parquet(path)
