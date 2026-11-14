"""DuckDB storage manager for the quantitative research platform.

This module provides a thin but reliable wrapper around DuckDB for reading and
writing research data, Parquet datasets, and point-in-time artifacts.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

import duckdb


class DuckDBManager:
    """Simple, reusable DuckDB connection manager."""

    def __init__(self, database_path: str | Path | None = None, *, read_only: bool = False) -> None:
        self.database_path = Path(database_path or "data/pit/main.duckdb")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.read_only = read_only

    @contextmanager
    def connect(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Create and yield a DuckDB connection."""

        connection = duckdb.connect(str(self.database_path), read_only=self.read_only)
        try:
            yield connection
        finally:
            connection.close()

    def execute(self, query: str, params: Optional[list[Any]] = None) -> duckdb.DuckDBPyConnection:
        """Execute a SQL query and return the connection."""

        with self.connect() as connection:
            if params is None:
                connection.execute(query)
            else:
                connection.execute(query, params)
            return connection

    def query(self, query: str, params: Optional[list[Any]] = None) -> Any:
        """Execute a query and return its result set."""

        with self.connect() as connection:
            if params is None:
                return connection.execute(query).fetchall()
            return connection.execute(query, params).fetchall()

    def create_table(self, table_name: str, schema: dict[str, str]) -> None:
        """Create a table from a simple name-to-type schema."""

        columns = ", ".join(f"{name} {dtype}" for name, dtype in schema.items())
        with self.connect() as connection:
            connection.execute(f"CREATE TABLE IF NOT EXISTS {table_name} ({columns})")

    def insert_dataframe(self, table_name: str, dataframe: Any) -> None:
        """Insert a pandas DataFrame into DuckDB."""

        with self.connect() as connection:
            connection.register("__temp_frame", dataframe)
            connection.execute(f"INSERT INTO {table_name} SELECT * FROM __temp_frame")

    def table_exists(self, table_name: str) -> bool:
        """Return True when the target table exists."""

        with self.connect() as connection:
            result = connection.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
                [table_name],
            ).fetchone()
            return bool(result and result[0] > 0)
