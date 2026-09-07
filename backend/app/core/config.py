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

    # CORS Configuration
    CORS_ORIGINS: List[str] = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,https://sidwell.web.app,https://sidwell.firebaseapp.com",
        ).split(",")
        if origin.strip()
    ]

settings = Settings()
