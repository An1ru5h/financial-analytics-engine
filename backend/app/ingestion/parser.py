import csv
import io
from sqlalchemy.orm import Session
from datetime import datetime
from app.db.models import Transaction, Budget

def parse_csv_file(csv_text: str, db: Session) -> int:
    reader = csv.DictReader(io.StringIO(csv_text))
    records = []
    
    # Simple heuristic to determine if it's budget or transaction data
    headers = reader.fieldnames
    if not headers:
        raise ValueError("Empty CSV file")
        
    is_budget = "budget_amount" in [h.lower() for h in headers]
    
    for row in reader:
        # Standardize keys
        normalized_row = {k.strip().lower(): v.strip() for k, v in row.items()}
        
        try:
            if is_budget:
                budget = Budget(
                    period_start=datetime.strptime(normalized_row['period_start'], "%Y-%m-%d").date(),
                    period_end=datetime.strptime(normalized_row['period_end'], "%Y-%m-%d").date(),
                    account=normalized_row['account'],
                    department=normalized_row['department'],
                    category=normalized_row['category'],
                    region=normalized_row['region'],
                    budget_amount=float(normalized_row['budget_amount']),
                    currency=normalized_row.get('currency', 'USD')
                )
                db.add(budget)
            else:
                amount_key = 'amount' if 'amount' in normalized_row else 'cost'
                transaction = Transaction(
                    date=datetime.strptime(normalized_row['date'], "%Y-%m-%d").date(),
                    account=normalized_row['account'],
                    department=normalized_row['department'],
                    category=normalized_row['category'],
                    region=normalized_row['region'],
                    vendor=normalized_row['vendor'],
                    amount=float(normalized_row[amount_key]),
                    currency=normalized_row.get('currency', 'USD')
                )
                db.add(transaction)
            records.append(row)
        except Exception as e:
            db.rollback()
            raise ValueError(f"Error parsing row {row}: {str(e)}")
            
    db.commit()
    return len(records)
