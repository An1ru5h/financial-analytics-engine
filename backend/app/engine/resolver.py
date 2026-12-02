"""Resolve a dataset_id (per org) to a live execution context.

Also owns creation of the built-in "Sample Data" source so a fresh org always
has something to query and every legacy demo prompt keeps working.
"""
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.connectors.app_table_connector import AppTableConnector
from app.connectors.base import SourceConnector
from app.connectors.factory import get_connector
from app.db import models

SAMPLE_SOURCE_NAME = "Sample Data (Built-in)"

# Pre-mapped semantic roles for the seeded sample tables.
_SAMPLE_FIELDS = {
    "transactions": [
        ("date", "date", "date"),
        ("account", "string", "dimension"),
        ("department", "string", "dimension"),
        ("category", "string", "dimension"),
        ("region", "string", "dimension"),
        ("vendor", "string", "dimension"),
        ("amount", "number", "measure"),
        ("currency", "string", "dimension"),
    ],
    "budgets": [
        ("period_start", "date", "date"),
        ("period_end", "date", "date"),
        ("account", "string", "dimension"),
        ("department", "string", "dimension"),
        ("category", "string", "dimension"),
        ("region", "string", "dimension"),
        ("budget_amount", "number", "measure"),
        ("currency", "string", "dimension"),
    ],
    "headcount": [
        ("period_start", "date", "date"),
        ("period_end", "date", "date"),
        ("department", "string", "dimension"),
        ("region", "string", "dimension"),
        ("headcount", "number", "measure"),
        ("avg_fully_loaded_cost", "number", "measure"),
    ],
    # A larger, non-financial dataset for exercising the generic engine.
    "sample_sales_orders": [
        ("order_date", "date", "date"),
        ("region", "string", "dimension"),
        ("channel", "string", "dimension"),
        ("category", "string", "dimension"),
        ("product", "string", "dimension"),
        ("customer_segment", "string", "dimension"),
        ("units", "number", "measure"),
        ("revenue", "number", "measure"),
        ("cost", "number", "measure"),
        ("revenue_target", "number", "target"),
    ],
}

_DISPLAY_NAMES = {
    "transactions": "Transactions",
    "budgets": "Budgets",
    "headcount": "Headcount",
    "sample_sales_orders": "Sample Sales Orders (25k rows)",
}


@dataclass
class DatasetContext:
    dataset: models.Dataset
    data_source: models.DataSource
    connector: SourceConnector

    @property
    def is_legacy_financial(self) -> bool:
        return (
            self.data_source.kind == "sample"
            and self.dataset.physical_name in ("transactions", "budgets")
        )


def ensure_sample_source(db: Session, org_id: int) -> models.DataSource:
    """The org's one built-in sample source, created if it does not exist yet.

    Check-then-insert is not safe here and the duplicates proved it: four
    endpoints call this, the Data Sources page loads three of them at once,
    and two requests that both found nothing both inserted. An organisation
    ended up with two "Sample Data (Built-in)" sources and six datasets, with
    the extra copies milliseconds apart. The unique indexes added in
    d4c8e1f73a02 make the second insert fail instead of succeeding, and the
    loser re-reads the row the winner committed.
    """
    def _existing() -> Optional[models.DataSource]:
        return (
            db.query(models.DataSource)
            .filter(models.DataSource.org_id == org_id, models.DataSource.kind == "sample")
            .order_by(models.DataSource.id)
            .first()
        )

    src = _existing()
    if src is None:
        src = models.DataSource(
            org_id=org_id,
            name=SAMPLE_SOURCE_NAME,
            kind="sample",
            config_json={},
            status="connected",
        )
        try:
            # A SAVEPOINT, not the outer transaction: a plain rollback here
            # would also discard whatever this call had already created.
            with db.begin_nested():
                db.add(src)
                db.flush()
        except IntegrityError:
            # Another request created it between our read and our insert.
            # The SAVEPOINT rollback has already discarded our pending row.
            src = _existing()
            if src is None:
                raise

    for physical, fields in _SAMPLE_FIELDS.items():
        ds = (
            db.query(models.Dataset)
            .filter(
                models.Dataset.org_id == org_id,
                models.Dataset.data_source_id == src.id,
                models.Dataset.physical_name == physical,
            )
            .first()
        )
        if ds is None:
            ds = models.Dataset(
                org_id=org_id,
                data_source_id=src.id,
                physical_name=physical,
                display_name=_DISPLAY_NAMES.get(physical, physical.replace("_", " ").title()),
                kind="table",
                schema_snapshot_json={"columns": [f[0] for f in fields]},
            )
            try:
                with db.begin_nested():
                    db.add(ds)
                    db.flush()
            except IntegrityError:
                # Same race, one level down: both requests got past the source
                # check with the same src.id. The fields belong to whichever
                # dataset won, so this one has nothing left to do.
                continue
            for name, dtype, role in fields:
                db.add(
                    models.Field(
                        dataset_id=ds.id,
                        name=name,
                        data_type=dtype,
                        semantic_role=role,
                        display_name=name.replace("_", " ").title(),
                    )
                )
    db.commit()
    return src


def default_dataset(db: Session, org_id: int) -> models.Dataset:
    ensure_sample_source(db, org_id)
    return (
        db.query(models.Dataset)
        .join(models.DataSource, models.Dataset.data_source_id == models.DataSource.id)
        .filter(
            models.Dataset.org_id == org_id,
            models.DataSource.kind == "sample",
            models.Dataset.physical_name == "transactions",
        )
        .first()
    )


def get_dataset_context(
    db: Session, org_id: int, dataset_id: Optional[int]
) -> DatasetContext:
    if dataset_id is None:
        dataset = default_dataset(db, org_id)
    else:
        dataset = (
            db.query(models.Dataset)
            .filter(models.Dataset.id == dataset_id, models.Dataset.org_id == org_id)
            .first()
        )
        if dataset is None:
            raise ValueError(f"Dataset {dataset_id} not found for this organization.")

    data_source = db.get(models.DataSource, dataset.data_source_id)
    return DatasetContext(
        dataset=dataset, data_source=data_source, connector=_connector_for(dataset, data_source)
    )


def _connector_for(
    dataset: models.Dataset, data_source: models.DataSource
) -> SourceConnector:
    """How to read this dataset's rows.

    A scheduled pull writes its rows into a staging table in the app-state DB
    (app/tasks/pull.py) but registers the Dataset against the live source they
    came from. Reading such a dataset through the live source's connector asks
    that source for a table it has never heard of -- a sqlite/Postgres source
    raises "no such table", and QuickBooks has no such concept at all -- so the
    staging copy is read with its own connector.

    `data_source` deliberately stays the live source either way: it is still
    where the figures came from, which is what the audit trail and the system
    prompt report.
    """
    if dataset.kind == "staging":
        return AppTableConnector(dataset.physical_name)
    return get_connector(data_source)
