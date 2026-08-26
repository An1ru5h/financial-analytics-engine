from pydantic import BaseModel, ConfigDict
from datetime import date

class TransactionBase(BaseModel):
    date: date
    account: str
    department: str
    category: str
    region: str
    vendor: str
    amount: float
    currency: str = "USD"

class TransactionCreate(TransactionBase):
    pass

class Transaction(TransactionBase):
    id: int

    model_config = ConfigDict(from_attributes=True)

class BudgetBase(BaseModel):
    period_start: date
    period_end: date
    account: str
    department: str
    category: str
    region: str
    budget_amount: float
    currency: str = "USD"

class BudgetCreate(BudgetBase):
    pass

class Budget(BudgetBase):
    id: int

    model_config = ConfigDict(from_attributes=True)
