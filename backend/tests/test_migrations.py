"""`alembic upgrade head` must produce the whole schema, on its own.

Six models once had no migration -- email_otps, workflows, workflow_runs,
workflow_step_runs, workflow_approvals, activity_events. Nothing noticed,
because `main.py` runs SQLAlchemy's `create_all` at startup when
CREATE_TABLES_ON_START is true (the default in cloud mode) and that quietly
created them on first boot. The migrations produced 32 of the 39 tables the app
needs and the app worked anyway.

The gap only shows where create_all does not run: a private install sets
CREATE_TABLES_ON_START=false and runs `migrate` as a release job, so those
tables would be absent and email sign-in, the activity feed and workflows
would fail at runtime rather than at boot.

The test suite could not catch it either: conftest builds its database with
create_all from the current models, so tests always see a correct schema no
matter what the migrations say. This file closes that hole by migrating an
empty database and comparing the result with the models.

It runs in a subprocess on purpose. alembic/env.py calls
`fileConfig(config.config_file_name)`, which reconfigures logging for the whole
process and would silence the loggers test_deployment.py asserts on.
"""
import json
import os
import subprocess
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Migrate an empty database, then diff it against Base.metadata.
_SCRIPT = r"""
import json, os, sys
sys.path.insert(0, os.getcwd())
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

url = os.environ["TARGET_URL"]
cfg = Config(os.path.join(os.getcwd(), "alembic.ini"))
cfg.set_main_option("script_location", os.path.join(os.getcwd(), "alembic"))
command.upgrade(cfg, "head")

from app.db.base import Base
from app.db import models  # noqa: F401  registers every table on the metadata

insp = inspect(create_engine(url))
have = set(insp.get_table_names())
want = set(Base.metadata.tables)

columns = {}
for table in sorted(want & have):
    db_cols = {c["name"] for c in insp.get_columns(table)}
    model_cols = set(Base.metadata.tables[table].columns.keys())
    if db_cols != model_cols:
        columns[table] = {
            "missing": sorted(model_cols - db_cols),
            "unexpected": sorted(db_cols - model_cols),
        }

print("RESULT " + json.dumps({
    # Tables the models need that the migrations never create. Only create_all
    # would hide these.
    "missing_tables": sorted(want - have),
    # Tables the migrations create that no model declares. alembic_version is
    # alembic's own bookkeeping; sample_sales_orders is demo content written by
    # seed_sample_sales, not schema, and must NOT come from a migration.
    "unexpected_tables": sorted(have - want - {"alembic_version"}),
    "column_mismatches": columns,
    "table_count": len(have),
}))
"""


@pytest.fixture(scope="module")
def migrated(tmp_path_factory):
    db = tmp_path_factory.mktemp("migrated") / "fresh.db"
    url = f"sqlite:///{db.as_posix()}"
    env = {
        **os.environ,
        "TARGET_URL": url,
        # env.py reads settings.APP_DATABASE_URL, which reads this.
        "APP_DATABASE_URL": url,
        # Keep the subprocess from inheriting anything that would change the
        # schema it builds.
        "CREATE_TABLES_ON_START": "false",
        "SEED_SAMPLE_DATA": "false",
    }
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300,
    )
    line = next(
        (ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")), None
    )
    assert line, (
        "migrating an empty database failed\n"
        f"exit={proc.returncode}\nstdout:\n{proc.stdout[-3000:]}\n"
        f"stderr:\n{proc.stderr[-3000:]}"
    )
    return json.loads(line[len("RESULT "):])


def test_every_model_has_a_table_after_migrating_an_empty_database(migrated):
    assert migrated["missing_tables"] == [], (
        "These models have no migration, so a deployment that does not run "
        "create_all (CREATE_TABLES_ON_START=false, as a private install sets) "
        "would be missing them: " + ", ".join(migrated["missing_tables"])
    )


def test_migrations_create_nothing_the_models_do_not_declare(migrated):
    # sample_sales_orders belongs to seed_sample_sales, not to a migration: a
    # customer install sets SEED_SAMPLE_DATA=false and must not get demo tables.
    assert migrated["unexpected_tables"] == [], (
        "Migrations create tables no model declares: "
        + ", ".join(migrated["unexpected_tables"])
    )


def test_every_migrated_table_has_the_columns_its_model_declares(migrated):
    assert migrated["column_mismatches"] == {}, (
        "A migration and its model disagree about columns. A column the model "
        "selects but the table lacks is a 500 on first query, which is how the "
        "missing datasets.last_refreshed_at surfaced:\n"
        + json.dumps(migrated["column_mismatches"], indent=2)
    )


def test_the_schema_is_not_suspiciously_small(migrated):
    # A guard against the diff passing because the migration run did almost
    # nothing (a broken chain, an early failure swallowed somewhere).
    assert migrated["table_count"] > 30, migrated
