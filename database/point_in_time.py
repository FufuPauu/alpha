"""Point-in-time data management helpers.

These helpers model the storage and retrieval of versioned datasets that must
remain consistent with their historical availability.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime,timezone
from hashlib import sha256
import json
import re
from tempfile import NamedTemporaryFile
from pathlib import Path
from typing import Any

import pandas as pd


@dataclass(slots=True)
class PointInTimeDataset:
    """A versioned dataset with an effective timestamp."""

    name: str
    version: str
    path: Path
    created_at: datetime


class PointInTimeManager:
    """Manage point-in-time datasets on disk."""

    def __init__(self, root_dir: str | Path | None = None) -> None:
        self.root_dir = Path(root_dir or "data/pit")
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def save(self, dataframe: pd.DataFrame, name: str, *, version: str | None = None) -> PointInTimeDataset:
        """Persist a dataframe as a versioned point-in-time dataset."""

        version_value = version or "v1"
        timestamp = datetime.now(timezone.utc)
        path = self._path(name,version_value)
        lock=path.with_suffix(".lock")
        with lock.open("x") as reservation:
            reservation.close()  # Keep the reservation path, not an open Windows file handle.
            try:
                if path.exists():raise FileExistsError("Snapshot versions are immutable; choose a new version")
                with NamedTemporaryFile(dir=self.root_dir,suffix=".parquet",delete=False) as handle:temp=Path(handle.name)
                try:
                    dataframe.to_parquet(temp,index=False)
                    checksum=sha256(temp.read_bytes()).hexdigest()
                    meta=dict(created_at=timestamp.isoformat(),name=name,version=version_value,sha256=checksum,
                              availability="User-labelled availability/vintage columns; not certified provider PIT data")
                    temp.replace(path)
                    path.with_suffix(".json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
                finally:
                    if temp.exists():temp.unlink()
            finally:lock.unlink()
        return PointInTimeDataset(name=name, version=version_value, path=path, created_at=timestamp)

    def _path(self,name,version):
        if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",str(v)) or str(v) in {".",".."} for v in (name,version)):
            raise ValueError("Safe dataset name/version required")
        return self.root_dir/f"{name}_{version}.parquet"

    def load(self, name: str, *, version: str | None = None,as_of=None) -> pd.DataFrame:
        """Load a point-in-time dataset from disk."""

        version_value = version or "v1"
        path = self._path(name,version_value)
        if path.with_suffix(".lock").exists():raise RuntimeError("Snapshot write is in progress; retry after atomic publication")
        if not path.exists():
            raise FileNotFoundError(path)
        metadata={}
        meta_path=path.with_suffix(".json")
        if meta_path.exists():
            metadata=json.loads(meta_path.read_text(encoding="utf-8"))
            if sha256(path.read_bytes()).hexdigest()!=metadata.get("sha256"):raise ValueError("Snapshot checksum mismatch")
        result=pd.read_parquet(path)
        if as_of is not None:
            if not {"available_at","vintage_at"}<=set(result):raise ValueError("As-of filtering requires both publication availability and source vintage timestamps")
            cutoff=pd.Timestamp(as_of)
            if cutoff.tzinfo is None:raise ValueError("As-of cutoff requires a timezone")
            for field in ("available_at","vintage_at"):
                if any(pd.Timestamp(v).tzinfo is None for v in result[field]):raise ValueError("Availability and vintage timestamps require explicit timezones")
                result[field]=pd.to_datetime(result[field],utc=True,errors="raise")
            result=result[(result.available_at<=cutoff)&(result.vintage_at<=cutoff)].copy()
        result.attrs["pit_scope"]="Immutable user-labelled snapshot; available/vintage filtering does not prove provider history or eliminate restatements/survivorship"
        return result
