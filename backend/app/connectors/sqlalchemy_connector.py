import time
from typing import List, Optional

import polars as pl
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from app.connectors.base import (
    ColumnInfo,
    ConnectionResult,
    SourceConnector,
    TableInfo,
    normalize_type,
)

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
    """Postgres / MySQL source. Pushdown-capable, read-only."""

    def __init__(self, kind: str, config: dict, password: Optional[str]):
        if kind not in _DRIVERS:
            raise ValueError(f"Unsupported SQL source kind: {kind}")
        self.kind = kind
        self._config = config or {}
        self._url = build_url(kind, self._config, password)
        self._engine: Optional[Engine] = None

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
