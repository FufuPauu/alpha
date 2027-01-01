from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path
from uuid import uuid4


@lru_cache(maxsize=128)
def _read_immutable_history(path):
    from pyarrow import parquet

    return parquet.ParquetFile(path).read(use_threads=False).sort_by("at")


class HistoryStore:
    def __init__(self, root: Path):
        self.root = root / "prices"

    def write(self, symbol, retrieved_at, rows):
        import pyarrow as pa
        from pyarrow import parquet

        if not rows:
            return None
        self.root.mkdir(parents=True, exist_ok=True)
        key = sha256(f"{symbol}:{retrieved_at}:{rows[0]['at']}".encode()).hexdigest()
        target = self.root / (key + ".parquet")
        if target.exists():
            return key
        temp = self.root / (uuid4().hex + ".tmp")
        try:
            parquet.write_table(pa.Table.from_pylist(rows), temp, compression="zstd")
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        return key

    def read(self, key):
        if not isinstance(key, str) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("Referencia de histórico inválida.")
        path = self.root / (key + ".parquet")
        if not path.is_file():
            raise FileNotFoundError("El histórico del análisis no está disponible.")
        try:
            return _read_immutable_history(path).to_pylist()
        except (OSError,ValueError) as exc:
            raise OSError("No se pudo leer el histórico.") from exc
