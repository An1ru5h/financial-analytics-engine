import os
import logging
from fastapi import FastAPI, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
from fastapi.middleware.cors import CORSMiddleware

from app.db.session import engine, get_db, SessionLocal
from app.db import models
from app.db.base import Base
from app.api import ingestion, chat, sources, datasets, auth as auth_api, clients, invites, me
from app.core.config import settings
from app.db.sample_sales import seed_sample_sales, TABLE_NAME as SAMPLE_SALES_TABLE, table_exists

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("sidwell.main")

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
# Outside production we also allow any localhost/127.0.0.1 port, because the two
# frontends (app on :3000, marketing site on whatever CRA picks next) would
# otherwise fail preflight and surface as an unhelpful "Failed to fetch".
_is_production = settings.ENVIRONMENT.lower() in {"production", "prod"}

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_origin_regex=None if _is_production else r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_api.router)
app.include_router(ingestion.router)
app.include_router(chat.router)
app.include_router(sources.router)
app.include_router(datasets.router)
app.include_router(clients.router)
app.include_router(invites.router)
app.include_router(me.router)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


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

    llm_configured = bool(settings.OPENROUTER_API_KEY)

    return {
        "status": "ok" if db_status == "healthy" and llm_configured else "degraded",
        "service": "sidwell-backend",
        "build": os.getenv("RENDER_GIT_COMMIT", "local")[:7],
        "environment": settings.ENVIRONMENT,
        "auth_optional": settings.AUTH_OPTIONAL,
        "database": {"status": db_status, "engine": engine.dialect.name},
        "llm": {"configured": llm_configured},
        "sample_sales_rows": sample_sales_rows,
    }
