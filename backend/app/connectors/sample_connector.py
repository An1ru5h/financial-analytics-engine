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

# The built-in sample source exposes these seeded tables: the classic 2-table
# financial demo, plus a larger synthetic sales ledger for the generic engine.
SAMPLE_TABLES = ("transactions", "budgets", "headcount", "sample_sales_orders")


class SampleConnector(SourceConnector):
    """The always-available built-in demo source (seeded transactions/budgets).

    Backed by the app-state database, but exercised through the same connector
    interface as real sources so there is a single execution path.
    """

    kind = "sample"

    def sa_engine(self):
        return app_engine

    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        with app_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return ConnectionResult(
            ok=True,
            message="Built-in sample dataset is available.",
            latency_ms=int((time.perf_counter() - started) * 1000),
            diagnostics={"read_only": True, "built_in": True},
        )

    def list_tables(self) -> List[TableInfo]:
        return [TableInfo(name=t, kind="table") for t in SAMPLE_TABLES]

    def introspect(self, table: str) -> List[ColumnInfo]:
        if table not in SAMPLE_TABLES:
            raise ValueError(f"Unknown sample table: {table}")
        insp = inspect(app_engine)
        return [
            ColumnInfo(
                name=c["name"],
                raw_type=str(c["type"]),
                normalized_type=normalize_type(str(c["type"])),
            )
            for c in insp.get_columns(table)
        ]

    def _q(self, ident: str) -> str:
        return '"' + ident.replace('"', '""') + '"'

    def read_table(
        self, table: str, columns: Optional[List[str]] = None, limit: Optional[int] = None
    ) -> pl.DataFrame:
        if table not in SAMPLE_TABLES:
            raise ValueError(f"Unknown sample table: {table}")
        cols_sql = ", ".join(self._q(c) for c in columns) if columns else "*"
        sql = f"SELECT {cols_sql} FROM {self._q(table)}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        with app_engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(text(sql))]
        return pl.DataFrame(rows) if rows else pl.DataFrame()
