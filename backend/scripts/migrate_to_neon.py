"""Move the app database from Render Postgres to Neon, without pg_dump.

Why not pg_dump: it is not installed on the machine this was written for, and
neither is Docker or psql. This needs only psycopg2, which the app already
depends on.

Why that is not merely a workaround: the schema comes from Alembic rather than
from a dump, so what lands on Neon is exactly what the application expects at
revision head -- not whatever the old database happened to have drifted into.
Only rows are copied.

    # 1. look, change nothing
    python scripts/migrate_to_neon.py inspect

    # 2. build the schema on Neon at Alembic head (ordinary alembic, no
    #    special tooling -- this is the app's own migration path)
    APP_DATABASE_URL="$NEON_DATABASE_URL" python -m alembic upgrade head

    # 3. copy the rows, then verify every count matches
    python scripts/migrate_to_neon.py copy

Both URLs are read from the environment and are never printed, not even on
error -- a connection string carries its password, and these messages end up
in terminal scrollback:

    RENDER_DATABASE_URL   the source (Render "External Database URL")
    NEON_DATABASE_URL     the target (Neon DIRECT string, no -pooler)

Safety: `copy` refuses to run if the target already holds rows, so it cannot
silently double-insert when re-run. Nothing is ever written to the source.
"""
from __future__ import annotations

import io
import os
import sys

import psycopg2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.base import Base  # noqa: E402
from app.db import models  # noqa: F401,E402  (import registers every table)

VERSION_TABLE = "alembic_version"


def _url(name: str) -> str:
    v = (os.environ.get(name) or "").strip()
    if not v:
        sys.exit(
            f"{name} is not set.\n"
            "Set both without echoing them, e.g. in bash:\n"
            '  export RENDER_DATABASE_URL="$(cat /path/to/render-url.txt)"\n'
            '  export NEON_DATABASE_URL="$(cat /path/to/neon-url.txt)"'
        )
    if v.startswith("postgres://"):  # SQLAlchemy/psycopg2 spelling
        v = v.replace("postgres://", "postgresql://", 1)
    return v


def _connect(name: str):
    try:
        return psycopg2.connect(_url(name))
    except Exception as e:
        # psycopg2 puts the host in the message but not the password. Still,
        # only the class and a short reason are surfaced.
        sys.exit(f"Could not connect using {name}: {type(e).__name__}: {str(e)[:200]}")


def _tables(cur) -> dict:
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
    )
    names = [r[0] for r in cur.fetchall()]
    out = {}
    for t in names:
        cur.execute(f'SELECT count(*) FROM "{t}"')
        out[t] = cur.fetchone()[0]
    return out


def _revision(cur):
    cur.execute(
        "SELECT to_regclass(%s) IS NOT NULL", (f"public.{VERSION_TABLE}",)
    )
    if not cur.fetchone()[0]:
        return None
    cur.execute(f"SELECT version_num FROM {VERSION_TABLE}")
    row = cur.fetchone()
    return row[0] if row else None


def _columns(cur, table) -> list:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
        (table,),
    )
    return [r[0] for r in cur.fetchall()]


def cmd_inspect() -> int:
    """Answer the only question that decides whether a migration is needed."""
    src = _connect("RENDER_DATABASE_URL")
    dst = _connect("NEON_DATABASE_URL")
    sc, dc = src.cursor(), dst.cursor()

    s_tables, d_tables = _tables(sc), _tables(dc)
    s_rev, d_rev = _revision(sc), _revision(dst.cursor())

    print("SOURCE (Render)")
    print(f"  alembic revision: {s_rev or '(none)'}")
    print(f"  tables: {len(s_tables)}   rows in total: {sum(s_tables.values())}")
    with_rows = {t: n for t, n in s_tables.items() if n}
    if with_rows:
        print("  tables holding rows:")
        for t, n in sorted(with_rows.items(), key=lambda kv: -kv[1]):
            print(f"      {n:>9,}  {t}")
    else:
        print("  every table is empty")

    print("TARGET (Neon)")
    print(f"  alembic revision: {d_rev or '(none)'}")
    print(f"  tables: {len(d_tables)}   rows in total: {sum(d_tables.values())}")

    sc.close(); src.close(); dc.close(); dst.close()
    return 0


def cmd_copy(force: bool = False) -> int:
    src = _connect("RENDER_DATABASE_URL")
    dst = _connect("NEON_DATABASE_URL")
    sc, dc = src.cursor(), dst.cursor()

    s_rev, d_rev = _revision(sc), _revision(dc)
    if s_rev and d_rev and s_rev != d_rev:
        sys.exit(
            f"Schema versions differ: source is at {s_rev}, target at {d_rev}.\n"
            "Copying rows between different schemas would fail halfway or put\n"
            "values in the wrong columns. Bring the source up to head first."
        )

    existing = {t: n for t, n in _tables(dc).items() if n and t != VERSION_TABLE}
    if existing and not force:
        sys.exit(
            "The target already holds rows: "
            + ", ".join(f"{t}={n}" for t, n in sorted(existing.items()))
            + "\nRefusing, so a re-run cannot double-insert. Pass --force only if\n"
            "you know these rows should be added to."
        )

    source_tables = _tables(sc)
    # sorted_tables is ordered so a table's foreign-key targets come first,
    # which is what lets the rows go in without disabling constraints -- Neon
    # gives no superuser, so session_replication_role is not available.
    planned = [t.name for t in Base.metadata.sorted_tables if t.name in source_tables]
    skipped = sorted(set(source_tables) - set(planned) - {VERSION_TABLE})
    if skipped:
        print(f"note: in the source but not in the app's models, so not copied: {', '.join(skipped)}")

    total = 0
    for table in planned:
        n = source_tables[table]
        if not n:
            continue
        cols = _columns(sc, table)
        target_cols = _columns(dc, table)
        missing = [c for c in cols if c not in target_cols]
        if missing:
            sys.exit(f"{table}: source columns absent from the target: {', '.join(missing)}")

        collist = ", ".join(f'"{c}"' for c in cols)
        buf = io.StringIO()
        sc.copy_expert(f'COPY (SELECT {collist} FROM "{table}") TO STDOUT WITH (FORMAT csv)', buf)
        buf.seek(0)
        dc.copy_expert(f'COPY "{table}" ({collist}) FROM STDIN WITH (FORMAT csv)', buf)
        dst.commit()
        total += n
        print(f"  copied {n:>9,}  {table}")

    # Sequences keep their own position, which COPY does not advance. Left
    # alone, the next insert would reuse an id that already exists.
    print("resetting sequences...")
    dc.execute("""
        SELECT c.relname, a.attname, pg_get_serial_sequence(quote_ident(c.relname), a.attname)
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE c.relkind = 'r' AND pg_get_serial_sequence(quote_ident(c.relname), a.attname) IS NOT NULL
    """)
    for relname, attname, seq in dc.fetchall():
        dc.execute(
            f'SELECT setval(%s, COALESCE((SELECT MAX("{attname}") FROM "{relname}"), 0) + 1, false)',
            (seq,),
        )
    dst.commit()

    print("verifying...")
    after = _tables(dc)
    bad = [
        (t, source_tables[t], after.get(t, 0))
        for t in planned
        if source_tables[t] != after.get(t, 0)
    ]
    if bad:
        for t, want, got in bad:
            print(f"  MISMATCH {t}: source {want}, target {got}")
        return 1

    print(f"OK: {total:,} rows copied, every table's count matches.")
    sc.close(); src.close(); dc.close(); dst.close()
    return 0


def main() -> int:
    args = sys.argv[1:]
    cmd = args[0] if args else ""
    if cmd == "inspect":
        return cmd_inspect()
    if cmd == "copy":
        return cmd_copy(force="--force" in args)
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
