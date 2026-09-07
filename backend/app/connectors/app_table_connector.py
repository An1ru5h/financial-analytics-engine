import time
from typing import List, Optional

import polars as pl
from sqlalchemy import inspect, text

from app.connectors.base import (
    ColumnInfo,
    ConnectionResult,
    SourceConnector,
    TableInfo,
    normalize_type,
)
from app.db.session import engine as app_engine


class AppTableConnector(SourceConnector):
    """A single physical table living in the app-state DB (uploaded files).

    Pushdown-capable via the app engine; scoped to exactly one table.
    """

    kind = "file"

    def __init__(self, physical_name: str):
        self.physical_name = physical_name

    def sa_engine(self):
        return app_engine

    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        ok = inspect(app_engine).has_table(self.physical_name)
        return ConnectionResult(
            ok=ok,
            message="Uploaded table is available." if ok else "Uploaded table is missing.",
            latency_ms=int((time.perf_counter() - started) * 1000),
            diagnostics={"read_only": True, "built_in": True},
        )

    def list_tables(self) -> List[TableInfo]:
        return [TableInfo(name=self.physical_name, kind="table")]

    def introspect(self, table: str) -> List[ColumnInfo]:
        insp = inspect(app_engine)
        return [
            ColumnInfo(
                name=c["name"],
                raw_type=str(c["type"]),
                normalized_type=normalize_type(str(c["type"])),
            )
            for c in insp.get_columns(self.physical_name)
        ]

    def _q(self, ident: str) -> str:
        return '"' + ident.replace('"', '""') + '"'

    def read_table(
        self, table: str, columns: Optional[List[str]] = None, limit: Optional[int] = None
    ) -> pl.DataFrame:
        cols_sql = ", ".join(self._q(c) for c in columns) if columns else "*"
        sql = f"SELECT {cols_sql} FROM {self._q(self.physical_name)}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        with app_engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(text(sql))]
        return pl.DataFrame(rows) if rows else pl.DataFrame()
