"""Collapse duplicate built-in sample sources and make duplicates impossible.

ensure_sample_source() checked for the org's sample source and inserted one
when it found none. Four endpoints call it and the Data Sources page loads
three of them at once, so two requests could both read "none" and both
insert. Two organisations in the live database ended up with two "Sample Data
(Built-in)" sources and six datasets each, the copies created milliseconds
apart -- the signature of exactly that race.

This merges each org's duplicates into its oldest sample source, repointing
everything that referenced a losing row so no history is lost, and then adds
the unique indexes that turn the losing insert into an IntegrityError the
caller handles.

Revision ID: d4c8e1f73a02
Revises: d2f5b8c31a47
"""
from alembic import op
import sqlalchemy as sa

revision = "d4c8e1f73a02"
down_revision = "d2f5b8c31a47"
branch_labels = None
depends_on = None

# Tables that point at a dataset, and at a data source.
_DATASET_REFS = [("fields", "dataset_id"), ("saved_analyses", "dataset_id"),
                 ("write_audit_log", "dataset_id")]
_SOURCE_REFS = [("close_periods", "data_source_id"), ("ledger_files", "data_source_id"),
                ("scheduled_pulls", "data_source_id"), ("group_entities", "data_source_id"),
                ("write_audit_log", "data_source_id"), ("activity_events", "data_source_id")]


def _tables(bind):
    return set(sa.inspect(bind).get_table_names())


def upgrade():
    bind = op.get_bind()
    present = _tables(bind)

    # --- 1. one sample source per org: keep the oldest -------------------
    dupes = bind.execute(sa.text(
        "SELECT org_id, MIN(id) AS keep FROM data_sources WHERE kind = 'sample' "
        "GROUP BY org_id HAVING COUNT(*) > 1"
    )).fetchall()

    for org_id, keep in dupes:
        losers = [r[0] for r in bind.execute(sa.text(
            "SELECT id FROM data_sources WHERE kind = 'sample' AND org_id = :o AND id != :k"
        ), {"o": org_id, "k": keep}).fetchall()]
        if not losers:
            continue

        for loser in losers:
            # Each losing dataset has a twin under the kept source with the
            # same physical_name. Move references onto the twin, then drop it.
            pairs = bind.execute(sa.text(
                "SELECT d.id AS dup_id, k.id AS keep_id FROM datasets d "
                "JOIN datasets k ON k.data_source_id = :keep "
                "AND k.physical_name = d.physical_name "
                "WHERE d.data_source_id = :loser"
            ), {"keep": keep, "loser": loser}).fetchall()

            for dup_id, keep_id in pairs:
                for table, col in _DATASET_REFS:
                    if table not in present:
                        continue
                    if table == "fields":
                        # Fields are regenerated from _SAMPLE_FIELDS and would
                        # collide on the twin; the duplicates just go.
                        bind.execute(sa.text("DELETE FROM fields WHERE dataset_id = :d"),
                                     {"d": dup_id})
                        continue
                    bind.execute(
                        sa.text(f"UPDATE {table} SET {col} = :k WHERE {col} = :d"),
                        {"k": keep_id, "d": dup_id},
                    )
                bind.execute(sa.text("DELETE FROM datasets WHERE id = :d"), {"d": dup_id})

            # A losing dataset with no twin (a physical_name the kept source
            # never got) is kept and simply reattached.
            bind.execute(sa.text(
                "UPDATE datasets SET data_source_id = :k WHERE data_source_id = :l"
            ), {"k": keep, "l": loser})

            for table, col in _SOURCE_REFS:
                if table not in present:
                    continue
                bind.execute(sa.text(f"UPDATE {table} SET {col} = :k WHERE {col} = :l"),
                             {"k": keep, "l": loser})

            bind.execute(sa.text("DELETE FROM data_sources WHERE id = :l"), {"l": loser})

    # --- 2. make it impossible from here on ------------------------------
    # Partial index: an org may hold many non-sample sources, but only one
    # sample source. Supported by both SQLite and PostgreSQL.
    op.create_index("uq_data_sources_one_sample_per_org", "data_sources", ["org_id"],
                    unique=True, sqlite_where=sa.text("kind = 'sample'"),
                    postgresql_where=sa.text("kind = 'sample'"))
    op.create_index("uq_datasets_source_physical", "datasets",
                    ["data_source_id", "physical_name"], unique=True)


def downgrade():
    op.drop_index("uq_datasets_source_physical", table_name="datasets")
    op.drop_index("uq_data_sources_one_sample_per_org", table_name="data_sources")
