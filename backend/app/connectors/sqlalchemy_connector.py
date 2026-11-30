import time
from typing import List, Optional

import polars as pl
from sqlalchemy import MetaData, Table, create_engine, inspect, text
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.engine import Engine

from app.connectors.base import (
    WRITE_MODES,
    ColumnInfo,
    ConnectionResult,
    SourceConnector,
    TableInfo,
    WriteResult,
    normalize_type,
)

_UPSERT_INSERT = {
    "postgres": postgresql.insert,
    "postgresql": postgresql.insert,
    "mysql": mysql.insert,
    "sqlite": sqlite_dialect.insert,
}

# Whitelisted source kinds -> SQLAlchemy driver prefix.
_DRIVERS = {
    "postgres": "postgresql+psycopg2",
    "postgresql": "postgresql+psycopg2",
    "mysql": "mysql+pymysql",
    "sqlite": "sqlite",
}

_DEFAULT_PORTS = {"postgres": 5432, "postgresql": 5432, "mysql": 3306}


def build_url(kind: str, config: dict, password: Optional[str]) -> str:
    from urllib.parse import quote_plus

    if kind == "sqlite":
        # `database` is a filesystem path.
        return f"sqlite:///{config.get('database', '')}"

    driver = _DRIVERS[kind]
    host = config.get("host", "localhost")
    from app.core import egress

    if not egress.host_allowed(str(host)):
        egress.check(f"{kind}://{host}", f"{kind} data source")  # logs and raises EgressBlocked
    port = config.get("port") or _DEFAULT_PORTS.get(kind, 5432)
    database = config.get("database", "")
    username = config.get("username", "")
    auth = ""
    if username:
        auth = quote_plus(username)
        if password:
            auth += f":{quote_plus(password)}"
        auth += "@"
    url = f"{driver}://{auth}{host}:{port}/{database}"
    query = []
    if config.get("sslmode"):
        query.append(f"sslmode={config['sslmode']}")
    if query:
        url += "?" + "&".join(query)
    return url


class SQLAlchemyConnector(SourceConnector):
    """Postgres / MySQL source. Pushdown-capable; read-only via sa_engine(),
    write-capable (append / upsert / replace) via write_rows()."""

    def __init__(self, kind: str, config: dict, password: Optional[str]):
        if kind not in _DRIVERS:
            raise ValueError(f"Unsupported SQL source kind: {kind}")
        self.kind = kind
        self._config = config or {}
        self._url = build_url(kind, self._config, password)
        self._engine: Optional[Engine] = None
        self._write_engine: Optional[Engine] = None

    # -- engine lifecycle ---------------------------------------------------
    def sa_engine(self) -> Engine:
        if self._engine is None:
            if self.kind == "sqlite":
                self._engine = create_engine(self._url)
            else:
                self._engine = create_engine(
                    self._url,
                    pool_pre_ping=True,
                    pool_size=3,
                    max_overflow=2,
                    pool_recycle=1800,
                    connect_args={"connect_timeout": 10},
                    execution_options={"postgresql_readonly": True}
                    if self.kind.startswith("postgres")
                    else {},
                )
        return self._engine

    def _write_sa_engine(self) -> Engine:
        # A separate pool rather than overriding sa_engine()'s
        # postgresql_readonly=True per-call: that option is a psycopg2
        # connection characteristic that can only be changed between
        # transactions, so reusing the read engine would mean either
        # threading readonly=False through every write call correctly or
        # risking it silently staying read-only. A second, ordinary engine
        # sidesteps that entirely -- writes just go through normal Core
        # insert/delete, same as any non-readonly connection would.
        if self._write_engine is None:
            if self.kind == "sqlite":
                self._write_engine = create_engine(self._url)
            else:
                self._write_engine = create_engine(
                    self._url,
                    pool_pre_ping=True,
                    pool_size=2,
                    max_overflow=1,
                    pool_recycle=1800,
                    connect_args={"connect_timeout": 10},
                )
        return self._write_engine

    # -- interface --------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        started = time.perf_counter()
        try:
            eng = self.sa_engine()
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
                version = None
                try:
                    if self.kind.startswith("postgres"):
                        version = conn.execute(text("SHOW server_version")).scalar()
                    elif self.kind == "mysql":
                        version = conn.execute(text("SELECT VERSION()")).scalar()
                except Exception:
                    pass
            latency = int((time.perf_counter() - started) * 1000)
            return ConnectionResult(
                ok=True,
                message=f"Connected to {self.kind} database '{self._config.get('database')}'.",
                latency_ms=latency,
                server_version=str(version) if version else None,
                diagnostics={"read_only": self.kind.startswith("postgres")},
            )
        except Exception as e:
            latency = int((time.perf_counter() - started) * 1000)
            return ConnectionResult(ok=False, message=str(e), latency_ms=latency)

    def list_tables(self) -> List[TableInfo]:
        insp = inspect(self.sa_engine())
        schema = self._config.get("schema")
        out: List[TableInfo] = []
        for name in insp.get_table_names(schema=schema):
            out.append(TableInfo(name=name, kind="table", schema=schema))
        for name in insp.get_view_names(schema=schema):
            out.append(TableInfo(name=name, kind="view", schema=schema))
        return sorted(out, key=lambda t: t.name)

    def introspect(self, table: str) -> List[ColumnInfo]:
        insp = inspect(self.sa_engine())
        schema = self._config.get("schema")
        cols = insp.get_columns(table, schema=schema)
        return [
            ColumnInfo(
                name=c["name"],
                raw_type=str(c["type"]),
                normalized_type=normalize_type(str(c["type"])),
            )
            for c in cols
        ]

    def _q(self, ident: str) -> str:
        if self.kind == "mysql":
            return "`" + ident.replace("`", "``") + "`"
        return '"' + ident.replace('"', '""') + '"'

    def read_table(
        self, table: str, columns: Optional[List[str]] = None, limit: Optional[int] = None
    ) -> pl.DataFrame:
        # Used for previews and as a pull fallback. Identifiers are validated by
        # the caller against the registered Field set before we get here.
        cols_sql = ", ".join(self._q(c) for c in columns) if columns else "*"
        schema = self._config.get("schema")
        qualified = f"{self._q(schema)}.{self._q(table)}" if schema else self._q(table)
        sql = f"SELECT {cols_sql} FROM {qualified}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self.sa_engine().connect() as conn:
            result = conn.execute(text(sql))
            rows = [dict(r._mapping) for r in result]
        return pl.DataFrame(rows) if rows else pl.DataFrame()

    # -- writes -------------------------------------------------------------
    def supports_write(self) -> bool:
        return True

    def write_rows(
        self,
        table: str,
        rows: List[dict],
        mode: str = "append",
        key_columns: Optional[List[str]] = None,
    ) -> WriteResult:
        if mode not in WRITE_MODES:
            raise ValueError(f"Unknown write mode {mode!r}. Must be one of {WRITE_MODES}.")
        if not rows:
            return WriteResult(ok=True, mode=mode, rows_written=0, message="No rows to write.")

        eng = self._write_sa_engine()
        schema = self._config.get("schema")
        tbl = Table(table, MetaData(), autoload_with=eng, schema=schema)

        if mode == "upsert":
            if key_columns is None:
                key_columns = [c.name for c in tbl.primary_key.columns]
            if not key_columns:
                raise ValueError(
                    f"Table '{table}' has no primary key -- upsert requires explicit key_columns."
                )

        # One transaction for the whole batch: an error on any row (a
        # constraint violation, a bad type, a missing column) rolls back
        # everything written so far in this call, not just that row.
        with eng.begin() as conn:
            if mode == "replace":
                conn.execute(tbl.delete())

            if mode == "upsert":
                stmt = self._upsert_statement(tbl, rows[0].keys(), key_columns)
                conn.execute(stmt, rows)
            else:
                conn.execute(tbl.insert(), rows)

        return WriteResult(ok=True, mode=mode, rows_written=len(rows))

    def _upsert_statement(self, tbl: Table, all_columns, key_columns: List[str]):
        """Dialect-specific INSERT .. ON CONFLICT/DUPLICATE KEY UPDATE,
        updating every column that isn't part of the conflict key."""
        insert_fn = _UPSERT_INSERT[self.kind]
        stmt = insert_fn(tbl)
        proposed = stmt.inserted if self.kind == "mysql" else stmt.excluded
        update_cols = {c: getattr(proposed, c) for c in all_columns if c not in key_columns}

        if self.kind == "mysql":
            if not update_cols:
                # Nothing besides the key to update -- update the key to
                # itself so a conflict is still a no-op success rather than
                # an ON DUPLICATE clause with no columns (a syntax error).
                k = key_columns[0]
                update_cols = {k: getattr(stmt.inserted, k)}
            return stmt.on_duplicate_key_update(**update_cols)
        if update_cols:
            return stmt.on_conflict_do_update(index_elements=key_columns, set_=update_cols)
        return stmt.on_conflict_do_nothing(index_elements=key_columns)
