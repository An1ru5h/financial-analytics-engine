import os
import sys
from datetime import date
import random

# Add the 'backend' directory to the Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.db.session import SessionLocal, engine, Base
from app.db.models import Transaction, Budget
def seed_data(db_session=None, force_recreate=False):
    if force_recreate:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    close_db = False
    if db_session is None:
        db = SessionLocal()
        close_db = True
    else:
        db = db_session
    try:
        departments = ["Sales", "Engineering", "Marketing", "HR", "Finance"]
        categories_exp = ["Software", "Hardware", "Travel", "Consulting", "Payroll", "Cloud"]
        categories_rev = ["Subscriptions", "Services", "Licenses"]
        regions = ["US", "EMEA", "APAC"]
        vendors = ["AWS", "Salesforce", "Google", "Microsoft", "WeWork", "Delta Airlines", "Internal"]
        
        # We will generate data for Jan 2026 to Jun 2026
        months = [
            (2026, 1, 31), (2026, 2, 28), (2026, 3, 31),
            (2026, 4, 30), (2026, 5, 31), (2026, 6, 30)
        ]
        
        # Add Expenses
        for year, month, days in months:
            for dept in departments:
                for cat in categories_exp:
                    for region in regions:
                        # Random actual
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
                        
                        # Add a budget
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
                        
        # Add Revenue (only for Sales dept to keep it realistic)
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
        print("Database successfully seeded with Revenue and Expense data for Jan-Jun 2026!")
    finally:
        if close_db:
            db.close()

if __name__ == "__main__":
    seed_data(force_recreate=True)
