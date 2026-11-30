"""Resolve a dataset_id (per org) to a live execution context.

Also owns creation of the built-in "Sample Data" source so a fresh org always
has something to query and every legacy demo prompt keeps working.
"""
from dataclasses import dataclass
from typing import Optional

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
    src = (
        db.query(models.DataSource)
        .filter(models.DataSource.org_id == org_id, models.DataSource.kind == "sample")
        .first()
    )
    if src is None:
        src = models.DataSource(
            org_id=org_id,
            name=SAMPLE_SOURCE_NAME,
            kind="sample",
            config_json={},
            status="connected",
        )
        db.add(src)
        db.flush()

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
            db.add(ds)
            db.flush()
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
