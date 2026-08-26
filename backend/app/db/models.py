from sqlalchemy import Column, Integer, String, Float, Date
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, nullable=False)
    account = Column(String, index=True, nullable=False)
    department = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    vendor = Column(String, index=True, nullable=False)
    amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")

class Budget(Base):
    __tablename__ = "budgets"

    id = Column(Integer, primary_key=True, index=True)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    account = Column(String, index=True, nullable=False)
    department = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    budget_amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")
