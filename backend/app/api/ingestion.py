from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.db.models import Transaction, Budget
from app.ingestion.parser import parse_csv_file
from datetime import date
import random
import io

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])

@router.post("/upload")
async def upload_financial_data(
    file: UploadFile = File(...), 
    db: Session = Depends(get_db)
):
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported")
    
    content = await file.read()
    try:
        text = content.decode("utf-8")
        records_inserted = parse_csv_file(text, db)
        return {"message": "Data ingested successfully", "records_inserted": records_inserted}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/seed")
def trigger_seed(db: Session = Depends(get_db)):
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
