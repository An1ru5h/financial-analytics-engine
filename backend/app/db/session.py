from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from app.core.config import settings

import os
import shutil

db_url = settings.DATABASE_URL

# Normalize 'postgres://' URLs (e.g. from Render/Heroku/Supabase) to 'postgresql://'
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)

if db_url.startswith("sqlite"):
    if os.environ.get("VERCEL"):
        # On Vercel serverless, copy local sidwell.db to /tmp if exists, or use /tmp/sidwell.db
        tmp_db = "/tmp/sidwell.db"
        local_db = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "sidwell.db")
        if not os.path.exists(tmp_db) and os.path.exists(local_db):
            try:
                shutil.copyfile(local_db, tmp_db)
            except Exception:
                pass
        db_url = f"sqlite:///{tmp_db}"

    engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False}
    )
else:
    # Production PostgreSQL / MySQL with connection pooling & health checks
    engine = create_engine(
        db_url,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_pre_ping=True
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

# Database dependency
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
