import os
from fastapi import FastAPI, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text
from fastapi.middleware.cors import CORSMiddleware

from app.db.session import engine, get_db, SessionLocal
from app.db import models
from app.db.base import Base
from app.api import ingestion, chat, sources, datasets
from app.core.config import settings
from app.db.sample_sales import seed_sample_sales, TABLE_NAME as SAMPLE_SALES_TABLE, table_exists

# Create database tables (Alembic is the source of truth in prod; this keeps
# local SQLite dev and fresh deploys working without a migration step).
Base.metadata.create_all(bind=engine)

# Auto-seed the sample financial dataset if empty.
try:
    with SessionLocal() as db_init:
        if db_init.query(models.Transaction).first() is None:
            import sys

            backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if backend_dir not in sys.path:
                sys.path.insert(0, backend_dir)
            from seed import seed_data

            seed_data(db_session=db_init)
except Exception as e:
    print(f"Auto-seed notification: {e}")

# Auto-seed the larger sample sales dataset (idempotent — no-ops once populated).
try:
    n = seed_sample_sales(engine)
    print(f"Sample sales dataset ready: {n} rows")
except Exception as e:
    print(f"Sample sales auto-seed notification: {e}")

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS — restricted to configured origins (credentials require an explicit list).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingestion.router)
app.include_router(chat.router)
app.include_router(sources.router)
app.include_router(datasets.router)


@app.get("/")
def read_root():
    return {
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "status": "operational",
    }


@app.get("/api/health")
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        db_status = "healthy"
    except Exception as e:
        db_status = f"degraded: {str(e)}"

    sample_sales_rows = None
    try:
        if table_exists(engine):
            sample_sales_rows = db.execute(text(f"SELECT COUNT(*) FROM {SAMPLE_SALES_TABLE}")).scalar()
    except Exception:
        pass

    return {
        "status": "ok",
        "service": "sidwell-backend",
        "build": os.getenv("RENDER_GIT_COMMIT", "local")[:7],
        "environment": settings.ENVIRONMENT,
        "auth_optional": settings.AUTH_OPTIONAL,
        "database": {"status": db_status, "engine": engine.dialect.name},
        "sample_sales_rows": sample_sales_rows,
    }
