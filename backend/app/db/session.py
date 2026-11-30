from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings, _db_url
from app.db.base import Base  # re-exported for backwards compatibility

import os
import shutil


def _normalize(url: str) -> str:
    # One rule, defined once: see app/core/config.py::_db_url. It fixes
    # 'postgres://' and, just as importantly, names psycopg2 explicitly
    # instead of trusting SQLAlchemy's default DBAPI, which changed in 2.1.
    # settings.APP_DATABASE_URL is already normalised; this covers any other
    # URL handed to build_engine.
    return _db_url(url)


def build_engine(db_url: str):
    db_url = _normalize(db_url)

    if db_url.startswith("sqlite"):
        if os.environ.get("VERCEL"):
            # On Vercel serverless, copy local sidwell.db to /tmp if it exists.
            tmp_db = "/tmp/sidwell.db"
            local_db = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                "sidwell.db",
            )
            if not os.path.exists(tmp_db) and os.path.exists(local_db):
                try:
                    shutil.copyfile(local_db, tmp_db)
                except Exception:
                    pass
            db_url = f"sqlite:///{tmp_db}"

        return create_engine(db_url, connect_args={"check_same_thread": False})

    # Production PostgreSQL / MySQL with connection pooling & health checks
    return create_engine(
        db_url,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_pre_ping=True,
    )


# The app-state engine. APP_DATABASE_URL defaults to DATABASE_URL (see config.py),
# so existing single-database deployments keep working unchanged.
engine = build_engine(settings.APP_DATABASE_URL)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# Database dependency
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
