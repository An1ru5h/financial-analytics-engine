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
from app.api import (
    ingestion,
    chat,
    sources,
    datasets,
    auth as auth_api,
    invites,
    me,
    mcp as mcp_api,
    writes,
    quickbooks as quickbooks_api,
    journal_entries,
    connectors as connectors_api,
    workflows as workflows_api,
    workbench as workbench_api,
    close as close_api,
    api_keys as api_keys_api,
    consolidation as consolidation_api,
    xero as xero_api,
    documents as documents_api,
    sandbox as sandbox_api,
)
from app.public_api.app import public_app
from app.core import llm, logs
from app.core.config import check_settings, settings
from app.db.sample_sales import seed_sample_sales, TABLE_NAME as SAMPLE_SALES_TABLE, table_exists
from app.tasks.scheduler import start_scheduler, shutdown_scheduler

logs.configure(level=os.getenv("LOG_LEVEL", "INFO"), fmt=settings.LOG_FORMAT)
logger = logging.getLogger("sidwell.main")


class UnsafeSettings(RuntimeError):
    """Settings that would make this deployment unsafe; the app won't start."""


# Refuse to start on unsafe settings in production or a customer's environment
# (docs/deployment/private-deployment.md); in local dev just say what's wrong.
_problems = check_settings(settings)
for _p in _problems:
    logger.warning("Setting problem: %s", _p)
if _problems and (settings.is_production or settings.is_private):
    raise UnsafeSettings("Sidwell won't start with these settings:\n- " + "\n- ".join(_problems))
logger.info("Starting Sidwell: environment=%s deployment=%s ai=%s", settings.ENVIRONMENT,
            settings.DEPLOYMENT_MODE, settings.LLM_PROVIDER)

# Create database tables. Alembic is the source of truth in a real deployment
# (CREATE_TABLES_ON_START=false there); this keeps local SQLite dev and the
# hosted demo working without a migration step.
if settings.CREATE_TABLES_ON_START:
    Base.metadata.create_all(bind=engine)

if settings.SEED_SAMPLE_DATA:
    # Auto-seed the sample financial dataset if empty.
    # Set FORCE_RESEED=1 to wipe existing rows and re-seed (activates new seed data).
    try:
        with SessionLocal() as db_init:
            force = os.getenv("FORCE_RESEED", "").strip() in ("1", "true", "yes")
            if force:
                logger.info("FORCE_RESEED=1: clearing sample data tables before re-seed")
                from app.db import models as _m
                db_init.query(_m.Headcount).delete()
                db_init.query(_m.Budget).delete()
                db_init.query(_m.Transaction).delete()
                db_init.commit()
            if force or db_init.query(models.Transaction).first() is None:
                import sys

                backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                if backend_dir not in sys.path:
                    sys.path.insert(0, backend_dir)
                from seed import seed_data

                seed_data(db_session=db_init)
    except Exception as e:
        logger.info("Auto-seed skipped: %s", e)

    # Auto-seed the larger sample sales dataset (idempotent — no-ops once populated).
    try:
        n = seed_sample_sales(engine)
        logger.info("Sample sales dataset ready: %s rows", n)
    except Exception as e:
        logger.info("Sample sales auto-seed skipped: %s", e)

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
app.include_router(invites.router)
app.include_router(me.router)
app.include_router(mcp_api.router)
app.include_router(writes.router)
app.include_router(quickbooks_api.router)
app.include_router(journal_entries.router)
app.include_router(connectors_api.router)
app.include_router(workflows_api.router)
app.include_router(workflows_api.activity_router)
app.include_router(workbench_api.router)
app.include_router(close_api.router)
app.include_router(api_keys_api.router)
app.include_router(consolidation_api.router)
app.include_router(xero_api.router)
app.include_router(documents_api.router)
app.include_router(sandbox_api.router)

# The public API: its own app, docs and error shape, at /v1 (app/public_api).
app.mount("/v1", public_app)


@app.middleware("http")
async def _request_id(request: Request, call_next):
    """Tag every log line with the request's id and echo it back (app/core/logs.py)."""
    rid = logs.new_request_id(request.headers.get("x-request-id"))
    token = logs.request_id.set(rid)
    try:
        response = await call_next(request)
    finally:
        logs.request_id.reset(token)
    response.headers["X-Request-ID"] = rid
    return response


@app.on_event("startup")
def _start_scheduler() -> None:
    # One worker runs scheduled pulls; API replicas run with SCHEDULER_ENABLED=false
    # so a pull never runs twice.
    if settings.SCHEDULER_ENABLED:
        start_scheduler()
    else:
        logger.info("Scheduler off on this instance (SCHEDULER_ENABLED=false).")
    # Find out whether the AI model actually works, rather than waiting for a
    # user to discover it. In a background thread: a provider that hangs must
    # not delay the port opening, and a failed check is never fatal.
    llm.verify_in_background()


@app.on_event("shutdown")
def _stop_scheduler() -> None:
    shutdown_scheduler()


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


def _database_status(db: Session) -> str:
    try:
        db.execute(text("SELECT 1"))
        return "healthy"
    except Exception as e:
        # The detail goes to the log only: a health endpoint is often reachable
        # by more people than the logs are, and driver errors can name hosts.
        logger.error("Health check: database unreachable: %s", e)
        return "unreachable"


def _migration_status(db: Session) -> dict:
    """Whether the database schema is at the version this code expects."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        cfg = Config(os.path.join(backend_dir, "alembic.ini"))
        cfg.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
        expected = ScriptDirectory.from_config(cfg).get_current_head()
    except Exception as e:
        logger.error("Health check: can't read migrations: %s", e)
        return {"current": None, "expected": None, "at_head": False}
    try:
        current = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        db.rollback()
        current = None
    return {"current": current, "expected": expected, "at_head": current == expected}


@app.get("/api/health/live")
def health_live():
    """Liveness probe: the process is up and answering. No dependencies."""
    return {"status": "ok"}


@app.get("/api/health/ready")
def health_ready(db: Session = Depends(get_db)):
    """Readiness probe: send traffic here only when the database is reachable
    and (in a real deployment) migrated to the schema this code expects."""
    database = _database_status(db)
    migrations = _migration_status(db) if database == "healthy" else None
    strict = settings.is_production or settings.is_private
    ready = database == "healthy" and (not strict or bool(migrations and migrations["at_head"]))
    body = {"status": "ready" if ready else "not_ready", "database": database, "migrations": migrations}
    return JSONResponse(status_code=200 if ready else 503, content=body)


@app.get("/api/health")
def health_check(db: Session = Depends(get_db), verify_ai: bool = False):
    """Full status. `?verify_ai=true` asks the AI provider for real.

    That call is cached and throttled in app/core/llm.py, so this endpoint
    being unauthenticated cannot be used to spend the deployment's credits:
    however often it is asked, at most one provider call happens per
    LLM_VERIFY_TTL_SECONDS. Without the flag, the last known verdict is
    reported and nothing is called.
    """
    db_status = _database_status(db)

    sample_sales_rows = None
    try:
        if table_exists(engine):
            sample_sales_rows = db.execute(text(f"SELECT COUNT(*) FROM {SAMPLE_SALES_TABLE}")).scalar()
    except Exception:
        pass

    ai = llm.describe(verify=verify_ai)
    # A key that is merely present used to read as healthy right up until
    # someone asked a question. "unverified" is not a failure -- no check has
    # run yet -- but a provider that has actually refused us is degraded, and
    # "disabled" is a deliberate configuration rather than a fault.
    ai_ok = ai["verified"]["status"] in ("ok", "unverified", "disabled") and (
        ai["configured"] or ai["provider"] == "disabled")
    return {
        "status": "ok" if db_status == "healthy" and ai_ok else "degraded",
        "service": "sidwell-backend",
        # `or`, not getenv's default: the Dockerfile always defines
        # SIDWELL_BUILD, so a two-argument getenv found "" (or the ARG's own
        # placeholder) and never reached RENDER_GIT_COMMIT. Every deployed
        # image reported "local" and no one could tell which commit was
        # answering -- including during a release, when that is the one
        # question worth asking.
        "build": (os.getenv("SIDWELL_BUILD") or os.getenv("RENDER_GIT_COMMIT")
                  or "local")[:12],
        "environment": settings.ENVIRONMENT,
        "deployment": settings.DEPLOYMENT_MODE,
        "auth_optional": settings.AUTH_OPTIONAL,
        "database": {"status": db_status, "engine": engine.dialect.name},
        "llm": ai,
        "sample_sales_rows": sample_sales_rows,
    }
