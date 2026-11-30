from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional

import polars as pl


# Normalised semantic-friendly type buckets used across the platform.
STRING, NUMBER, DATE, BOOLEAN = "string", "number", "date", "boolean"

# append: plain INSERT of every row.
# upsert: INSERT, updating in place on a conflicting key (see key_columns).
# replace: delete all existing rows, then INSERT -- a full overwrite.
WRITE_MODES = ("append", "upsert", "replace")


def normalize_type(raw_type: str) -> str:
    t = (raw_type or "").lower()
    if any(k in t for k in ("int", "numeric", "decimal", "float", "double", "real", "money")):
        return NUMBER
    if any(k in t for k in ("date", "time", "timestamp")):
        return DATE
    if "bool" in t:
        return BOOLEAN
    return STRING


@dataclass
class ColumnInfo:
    name: str
    raw_type: str
    normalized_type: str = STRING

    def as_dict(self) -> dict:
        return {"name": self.name, "raw_type": self.raw_type, "type": self.normalized_type}


@dataclass
class TableInfo:
    name: str
    kind: str = "table"  # table | view
    schema: Optional[str] = None

    def as_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "schema": self.schema}


@dataclass
class ConnectionResult:
    ok: bool
    message: str
    latency_ms: int = 0
    server_version: Optional[str] = None
    diagnostics: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "success": self.ok,
            "message": self.message,
            "latency_ms": self.latency_ms,
            "server_version": self.server_version,
            "diagnostics": self.diagnostics,
        }


@dataclass
class WriteResult:
    ok: bool
    mode: str
    rows_written: int
    message: str = ""

    def as_dict(self) -> dict:
        return {
            "success": self.ok,
            "mode": self.mode,
            "rows_written": self.rows_written,
            "message": self.message,
        }


class SourceConnector(ABC):
    """A live handle to one customer data source.

    Two execution styles are supported by the query engine:
      * pushdown  — `sa_engine()` returns a SQLAlchemy Engine; the engine compiles
        an aggregation to native SQL and runs it in the source (only aggregates
        leave the source).
      * pull      — `sa_engine()` returns None; `read_table()` streams rows into a
        Polars DataFrame and the engine aggregates locally.
    """

    kind: str = "generic"

    @abstractmethod
    def test_connection(self) -> ConnectionResult: ...

    @abstractmethod
    def list_tables(self) -> List[TableInfo]: ...

    @abstractmethod
    def introspect(self, table: str) -> List[ColumnInfo]: ...

    def sa_engine(self):
        """Return a SQLAlchemy Engine for pushdown, or None to force the pull path."""
        return None

    def supports_pushdown(self) -> bool:
        return self.sa_engine() is not None

    @abstractmethod
    def read_table(
        self, table: str, columns: Optional[List[str]] = None, limit: Optional[int] = None
    ) -> pl.DataFrame: ...

    def supports_write(self) -> bool:
        return False

    def write_rows(
        self,
        table: str,
        rows: List[dict],
        mode: str = "append",
        key_columns: Optional[List[str]] = None,
    ) -> WriteResult:
        """Write `rows` into `table`. See WRITE_MODES for `mode`; `key_columns`
        is the unique/primary-key column set `upsert` conflicts on (ignored by
        append/replace). Must run as a single transaction: any row failing
        rolls back the whole batch, not just that row.

        Not every connector supports this (e.g. the shared built-in sample
        source never should); check supports_write() first."""
        raise NotImplementedError(f"{type(self).__name__} does not support writes.")

    def dialect(self) -> str:
        eng = self.sa_engine()
        return eng.dialect.name if eng is not None else "polars"
