"""A larger, realistic synthetic dataset for testing the generic (non-financial)
query path: an 18-month e-commerce order ledger with ~25k rows spanning four
regions, three channels, five categories, and an actual-vs-target measure.

Seeded once into the app-state database (idempotent) and exposed to every
organisation through the built-in "Sample Data" source alongside the classic
transactions/budgets tables — see app/engine/resolver.py.
"""
import random
from datetime import date, timedelta

from sqlalchemy import Column, Date, Float, Integer, MetaData, String, Table, func, inspect, select

TABLE_NAME = "sample_sales_orders"
TARGET_ROWS = 25_000
_BATCH_SIZE = 2000

REGIONS = ["US", "EMEA", "APAC", "LATAM"]
CHANNELS = ["Online", "Retail", "Wholesale"]
SEGMENTS = ["Consumer", "SMB", "Enterprise"]

# category -> [(product, unit_price), ...]
CATALOG = {
    "Electronics": [
        ("Wireless Earbuds", 89), ("4K Monitor", 349), ("Smart Watch", 229),
        ("Laptop Stand", 39), ("Bluetooth Speaker", 59),
    ],
    "Apparel": [
        ("Running Shoes", 79), ("Denim Jacket", 65), ("Yoga Pants", 45),
        ("Wool Sweater", 89), ("Rain Jacket", 99),
    ],
    "Home & Garden": [
        ("Air Purifier", 149), ("Cast Iron Pan", 55), ("LED Desk Lamp", 35),
        ("Throw Blanket", 29), ("Garden Hose", 25),
    ],
    "Sports & Outdoors": [
        ("Yoga Mat", 25), ("Camping Tent", 189), ("Dumbbell Set", 119),
        ("Cycling Helmet", 69), ("Hiking Backpack", 99),
    ],
    "Beauty & Personal Care": [
        ("Facial Serum", 42), ("Hair Dryer", 79), ("Electric Toothbrush", 55),
        ("Sunscreen SPF50", 18), ("Lip Balm Set", 12),
    ],
}

_REGION_WEIGHT = {"US": 0.42, "EMEA": 0.28, "APAC": 0.20, "LATAM": 0.10}
_CHANNEL_WEIGHT = {"Online": 0.55, "Retail": 0.30, "Wholesale": 0.15}


def _table(metadata: MetaData) -> Table:
    return Table(
        TABLE_NAME,
        metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("order_date", Date, nullable=False, index=True),
        Column("region", String(16), nullable=False, index=True),
        Column("channel", String(16), nullable=False, index=True),
        Column("category", String(64), nullable=False, index=True),
        Column("product", String(128), nullable=False, index=True),
        Column("customer_segment", String(16), nullable=False, index=True),
        Column("units", Integer, nullable=False),
        Column("revenue", Float, nullable=False),
        Column("cost", Float, nullable=False),
        Column("revenue_target", Float, nullable=False),
    )


def _weighted_choice(weights: dict, rng: random.Random):
    keys = list(weights.keys())
    return rng.choices(keys, weights=[weights[k] for k in keys], k=1)[0]


def _gen_rows(n: int, rng: random.Random, start: date, end: date):
    span_days = (end - start).days
    categories = list(CATALOG.keys())
    for _ in range(n):
        order_date = start + timedelta(days=rng.randint(0, span_days))
        category = rng.choice(categories)
        product, unit_price = rng.choice(CATALOG[category])
        units = rng.randint(1, 12)
        price_noise = rng.uniform(0.9, 1.12)
        revenue = round(unit_price * units * price_noise, 2)
        cost = round(revenue * rng.uniform(0.52, 0.74), 2)
        target = round(revenue * rng.uniform(0.85, 1.18), 2)
        yield {
            "order_date": order_date,
            "region": _weighted_choice(_REGION_WEIGHT, rng),
            "channel": _weighted_choice(_CHANNEL_WEIGHT, rng),
            "category": category,
            "product": product,
            "customer_segment": rng.choice(SEGMENTS),
            "units": units,
            "revenue": revenue,
            "cost": cost,
            "revenue_target": target,
        }


def seed_sample_sales(engine, n_rows: int = TARGET_ROWS, random_seed: int = 42) -> int:
    """Create + populate the big sample dataset if it isn't already full. Returns
    the row count after seeding (idempotent — safe to call on every startup)."""
    metadata = MetaData()
    table = _table(metadata)
    metadata.create_all(engine, tables=[table])

    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(table)).scalar() or 0
    if count >= n_rows:
        return count

    rng = random.Random(random_seed)
    end = date(2026, 6, 30)
    start = date(2025, 1, 1)  # 18-month window, trend-friendly

    remaining = n_rows - count
    inserted = 0
    batch = []
    with engine.begin() as conn:
        for row in _gen_rows(remaining, rng, start, end):
            batch.append(row)
            if len(batch) >= _BATCH_SIZE:
                conn.execute(table.insert(), batch)
                inserted += len(batch)
                batch = []
        if batch:
            conn.execute(table.insert(), batch)
            inserted += len(batch)

    return count + inserted


def table_exists(engine) -> bool:
    return inspect(engine).has_table(TABLE_NAME)
