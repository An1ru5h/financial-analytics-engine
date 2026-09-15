from fastapi import APIRouter, UploadFile, File, Depends, Form, HTTPException
from sqlalchemy.orm import Session
from app.db.session import get_db, engine as app_engine
from app.db import models
from app.db.models import Transaction, Budget
from app.core.auth import get_current_user
from app.ingestion.parser import parse_csv_file
from app.ingestion.loader import load_tabular, physical_table_name
from app.api.datasets import _default_role
from app.core.config import settings
from datetime import date
from typing import Optional
import random
import io

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])


def _check_upload_size(content: bytes) -> None:
    if len(content) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File too large — max {settings.MAX_UPLOAD_BYTES // (1024 * 1024)}MB.",
        )


@router.post("/dataset")
async def upload_dataset(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Load a CSV/XLSX file into a new queryable dataset (a 'file' source)."""
    display = (name or file.filename.rsplit(".", 1)[0]).strip()
    physical = physical_table_name(user.org_id, display)
    content = await file.read()
    _check_upload_size(content)
    try:
        columns, n_rows = load_tabular(app_engine, content, file.filename, physical)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    src = models.DataSource(
        org_id=user.org_id,
        name=f"{display} (file)",
        kind="file",
        config_json={"physical_name": physical, "original_filename": file.filename},
        status="connected",
    )
    db.add(src)
    db.flush()
    ds = models.Dataset(
        org_id=user.org_id,
        data_source_id=src.id,
        physical_name=physical,
        display_name=display or physical,
        kind="file",
        schema_snapshot_json={"columns": columns},
    )
    db.add(ds)
    db.flush()
    for c in columns:
        db.add(
            models.Field(
                dataset_id=ds.id,
                name=c["name"],
                data_type=c["type"],
                semantic_role=_default_role(c["name"], c["type"]),
                display_name=c["name"].replace("_", " ").title(),
            )
        )
    db.commit()
    return {"dataset_id": ds.id, "rows_loaded": n_rows, "columns": columns}

@router.post("/upload")
async def upload_financial_data(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported")
    
    content = await file.read()
    _check_upload_size(content)
    try:
        text = content.decode("utf-8")
        records_inserted = parse_csv_file(text, db)
        return {"message": "Data ingested successfully", "records_inserted": records_inserted}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/seed")
def trigger_seed(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    try:
        # Clear existing data
        db.query(Transaction).delete()
        db.query(Budget).delete()

        departments = ["Sales", "Engineering", "Marketing", "HR", "Finance"]
        categories_exp = ["Software", "Hardware", "Travel", "Consulting", "Payroll", "Cloud"]
        categories_rev = ["Subscriptions", "Services", "Licenses"]
        regions = ["US", "EMEA", "APAC"]
        vendors = ["AWS", "Salesforce", "Google", "Microsoft", "WeWork", "Delta Airlines", "Internal"]
        
        months = [
            (2026, 1, 31), (2026, 2, 28), (2026, 3, 31),
            (2026, 4, 30), (2026, 5, 31), (2026, 6, 30)
        ]
        
        # Add Expenses
        for year, month, days in months:
            for dept in departments:
                for cat in categories_exp:
                    for region in regions:
                        amt = round(random.uniform(5000, 50000), 2)
                        t = Transaction(
                            date=date(year, month, random.randint(1, days)),
                            account="Expenses",
                            department=dept,
                            category=cat,
                            region=region,
                            vendor=random.choice(vendors),
                            amount=amt,
                            currency="USD"
                        )
                        db.add(t)
                        
                        b = Budget(
                            period_start=date(year, month, 1),
                            period_end=date(year, month, days),
                            account="Expenses",
                            department=dept,
                            category=cat,
                            region=region,
                            budget_amount=round(amt * random.uniform(0.8, 1.2), 2),
                            currency="USD"
                        )
                        db.add(b)
                        
        # Add Revenue
        for year, month, days in months:
            for cat in categories_rev:
                for region in regions:
                    amt = round(random.uniform(50000, 200000), 2)
                    t = Transaction(
                        date=date(year, month, random.randint(1, days)),
                        account="Revenue",
                        department="Sales",
                        category=cat,
                        region=region,
                        vendor="Customer",
                        amount=amt,
                        currency="USD"
                    )
                    db.add(t)
                    
                    b = Budget(
                        period_start=date(year, month, 1),
                        period_end=date(year, month, days),
                        account="Revenue",
                        department="Sales",
                        category=cat,
                        region=region,
                        budget_amount=round(amt * random.uniform(0.9, 1.1), 2),
                        currency="USD"
                    )
                    db.add(b)
                    
        db.commit()
        return {"status": "success", "message": "Database seeded with synthetic Q1/Q2 2026 financial records"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to seed: {str(e)}")
