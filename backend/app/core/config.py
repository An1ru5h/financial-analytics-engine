import os
from typing import List
from dotenv import load_dotenv

load_dotenv()

class Settings:
    PROJECT_NAME: str = "Sidwell Financial Engine"
    VERSION: str = "1.0.0"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")

    # App-state database (organizations, users, data sources, datasets, history).
    # Falls back to the legacy DATABASE_URL, then to local SQLite for dev.
    APP_DATABASE_URL: str = os.getenv(
        "APP_DATABASE_URL",
        os.getenv("DATABASE_URL", "sqlite:///./sidwell.db"),
    )
    # Kept for backwards compatibility / the auto-seed path.
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./sidwell.db")

    # Database connection pool settings (for PostgreSQL/MySQL)
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "10"))
    DB_MAX_OVERFLOW: int = int(os.getenv("DB_MAX_OVERFLOW", "20"))
    DB_POOL_TIMEOUT: int = int(os.getenv("DB_POOL_TIMEOUT", "30"))
    DB_POOL_RECYCLE: int = int(os.getenv("DB_POOL_RECYCLE", "300"))

    # Symmetric key (Fernet) used to encrypt data-source credentials at rest.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    APP_SECRET_KEY: str = os.getenv("APP_SECRET_KEY", "")

    # AI Engine Credentials
    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")

    # Firebase project ID for ID-token verification (no default — must be set in prod).
    FIREBASE_PROJECT_ID: str = os.getenv("FIREBASE_PROJECT_ID", "")

    # When true, endpoints that require auth will accept unauthenticated requests
    # and fall back to a shared "local" org. Intended for local development only.
    AUTH_OPTIONAL: bool = os.getenv("AUTH_OPTIONAL", "true").lower() == "true"

    # --- Email sign-in codes (OTP) -----------------------------------------
    # Resend API key (https://resend.com). Without it, codes are logged rather
    # than emailed — allowed in dev, refused in production.
    RESEND_API_KEY: str = os.getenv("RESEND_API_KEY", "")
    OTP_FROM_EMAIL: str = os.getenv("OTP_FROM_EMAIL", "Sidwell <login@sidwell.ai>")
    OTP_TTL_SECONDS: int = int(os.getenv("OTP_TTL_SECONDS", "600"))  # 10 minutes
    OTP_MAX_ATTEMPTS: int = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
    OTP_RESEND_COOLDOWN_SECONDS: int = int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60"))

    # Canonical frontend origin used to build links sent in emails (e.g. an
    # invite link). Distinct from CORS_ORIGINS, which is a list of *allowed*
    # origins, not a single canonical one to build URLs against.
    FRONTEND_BASE_URL: str = os.getenv("FRONTEND_BASE_URL", "http://localhost:3000")

    # --- Operational limits -------------------------------------------------
    # Per-user request cap on the LLM-backed chat endpoints (sliding 60s window).
    CHAT_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "20"))
    # Max upload size (bytes) accepted by the dataset ingestion endpoints.
    MAX_UPLOAD_BYTES: int = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))

    # CORS Configuration
    CORS_ORIGINS: List[str] = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,"
            "https://sidwell.web.app,https://sidwell.firebaseapp.com,"
            "https://sidwell.ai,https://www.sidwell.ai",
        ).split(",")
        if origin.strip()
    ]

settings = Settings()
