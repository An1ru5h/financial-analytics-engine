"""Resolve a dataset_id (per org) to a live execution context.

Also owns creation of the built-in "Sample Data" source so a fresh org always
has something to query and every legacy demo prompt keeps working.
"""
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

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


def ensure_sample_source(db: Session, org_id: int, client_id: int) -> models.DataSource:
    """Auto-provisions the built-in sample DataSource + datasets, scoped to a
    single client — every client gets its own copy of the sample metadata
    (the underlying physical sample tables are still shared/org-wide, which
    is a pre-existing characteristic of the legacy sample data, unrelated to
    per-client isolation of real connected sources)."""
    src = (
        db.query(models.DataSource)
        .filter(
            models.DataSource.org_id == org_id,
            models.DataSource.client_id == client_id,
            models.DataSource.kind == "sample",
        )
        .first()
    )
    if src is None:
        src = models.DataSource(
            org_id=org_id,
            client_id=client_id,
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
                models.Dataset.client_id == client_id,
                models.Dataset.data_source_id == src.id,
                models.Dataset.physical_name == physical,
            )
            .first()
        )
        if ds is None:
            ds = models.Dataset(
                org_id=org_id,
                client_id=client_id,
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


def default_dataset(db: Session, org_id: int, client_id: int) -> models.Dataset:
    ensure_sample_source(db, org_id, client_id)
    return (
        db.query(models.Dataset)
        .join(models.DataSource, models.Dataset.data_source_id == models.DataSource.id)
        .filter(
            models.Dataset.org_id == org_id,
            models.Dataset.client_id == client_id,
            models.DataSource.kind == "sample",
            models.Dataset.physical_name == "transactions",
        )
        .first()
    )


def get_dataset_context(
    db: Session, org_id: int, client_id: int, dataset_id: Optional[int]
) -> DatasetContext:
    if dataset_id is None:
        dataset = default_dataset(db, org_id, client_id)
    else:
        dataset = (
            db.query(models.Dataset)
            .filter(
                models.Dataset.id == dataset_id,
                models.Dataset.org_id == org_id,
                models.Dataset.client_id == client_id,
            )
            .first()
        )
        if dataset is None:
            raise ValueError(f"Dataset {dataset_id} not found for this client.")

    data_source = db.get(models.DataSource, dataset.data_source_id)
    connector = get_connector(data_source)
    return DatasetContext(dataset=dataset, data_source=data_source, connector=connector)
