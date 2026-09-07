import os
import tempfile

from sqlalchemy import create_engine, text

from app.ingestion.loader import load_tabular, physical_table_name, sanitize_identifier


def test_sanitize():
    assert sanitize_identifier("Order Date") == "order_date"
    assert sanitize_identifier("2024 Total ($)") == "_2024_total"
    assert sanitize_identifier("") == "col"


def test_physical_name_scoped_by_org():
    assert physical_table_name(7, "My Sales").startswith("file_7_my_sales")


def test_load_csv_into_table():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_engine(f"sqlite:///{path}")
    csv = b"Order Date,Region,Revenue\n2026-01-01,US,100\n2026-01-02,EMEA,200\n"
    try:
        cols, n = load_tabular(eng, csv, "sales.csv", "file_1_sales")
        assert n == 2
        names = {c["name"]: c["type"] for c in cols}
        assert names["region"] == "string"
        assert names["revenue"] == "number"
        assert names["order_date"] == "date"
        with eng.connect() as c:
            total = c.execute(text('SELECT SUM(revenue) FROM "file_1_sales"')).scalar()
        assert total == 300
    finally:
        eng.dispose()
        try:
            os.remove(path)
        except OSError:
            pass
