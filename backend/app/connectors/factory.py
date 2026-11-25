import json
from datetime import datetime

from app.connectors.app_table_connector import AppTableConnector
from app.connectors.base import SourceConnector
from app.connectors.file_ledger import FileLedgerConnector
from app.connectors.netsuite_connector import NetSuiteConnector
from app.connectors.quickbooks_connector import QuickBooksConnector
from app.connectors.sample_connector import SampleConnector
from app.connectors.sqlalchemy_connector import SQLAlchemyConnector
from app.connectors.xero_connector import XeroConnector
from app.core.crypto import decrypt
from app.db import models

# "sqlite" is supported by the connector but intentionally NOT user-creatable
# through the API (see app/api/sources.py) — it points at a server-side file.
SQL_KINDS = ("postgres", "postgresql", "mysql", "sqlite")
SUPPORTED_KINDS = ("postgres", "postgresql", "mysql", "sample")
# Action connectors (no tables, just outbound actions). Currently unused.
ACTION_KINDS: tuple = ()


def get_connector(data_source: "models.DataSource") -> SourceConnector:
    kind = (data_source.kind or "").lower()
    if kind == "sample":
        return SampleConnector()
    if kind == "file":
        return AppTableConnector((data_source.config_json or {}).get("physical_name"))
    if kind in SQL_KINDS:
        password = decrypt(data_source.secret_ciphertext)
        return SQLAlchemyConnector(kind=kind, config=data_source.config_json or {}, password=password)
    if kind == "quickbooks":
        return _quickbooks_connector(data_source)
    if kind == "netsuite":
        return netsuite_connector(data_source)
    if kind == "ledger_file":
        return FileLedgerConnector(data_source)
    if kind == "xero":
        return xero_connector(data_source)

    raise ValueError(f"Unsupported data source kind: {data_source.kind!r}")


def _quickbooks_connector(data_source: "models.DataSource") -> QuickBooksConnector:
    cfg = data_source.config_json or {}
    secret = decrypt(data_source.secret_ciphertext)
    tokens = json.loads(secret) if secret else {}
    expires_raw = tokens.get("access_token_expires_at")
    expires_at = datetime.fromisoformat(expires_raw) if expires_raw else None
    return QuickBooksConnector(
        data_source_id=data_source.id,
        org_id=data_source.org_id,
        realm_id=cfg.get("realm_id"),
        environment=cfg.get("environment", "sandbox"),
        access_token=tokens.get("access_token"),
        refresh_token=tokens.get("refresh_token"),
        access_token_expires_at=expires_at,
    )


def xero_connector(data_source: "models.DataSource") -> XeroConnector:
    cfg = data_source.config_json or {}
    secret = decrypt(data_source.secret_ciphertext)
    tokens = json.loads(secret) if secret else {}
    expires_raw = tokens.get("access_token_expires_at")
    return XeroConnector(
        data_source_id=data_source.id, tenant_id=cfg.get("tenant_id"),
        access_token=tokens.get("access_token"), refresh_token=tokens.get("refresh_token"),
        expires_at=datetime.fromisoformat(expires_raw) if expires_raw else None,
        entity=cfg.get("tenant_name") or data_source.name, currency=cfg.get("currency"),
    )


def netsuite_connector(data_source: "models.DataSource") -> NetSuiteConnector:
    cfg = data_source.config_json or {}
    secret = decrypt(data_source.secret_ciphertext)
    creds = json.loads(secret) if secret else {}
    return NetSuiteConnector(
        account_id=cfg.get("account_id", ""),
        consumer_key=creds.get("consumer_key", ""),
        consumer_secret=creds.get("consumer_secret", ""),
        token_id=creds.get("token_id", ""),
        token_secret=creds.get("token_secret", ""),
        subsidiary_id=cfg.get("subsidiary_id"),
        accounting_book_id=cfg.get("accounting_book_id"),
        entity=data_source.name,
        currency=cfg.get("currency"),
    )


def connector_from_params(kind: str, config: dict, password: str | None) -> SourceConnector:
    """Build a connector directly from request params (used by the pre-save test)."""
    kind = (kind or "").lower()
    if kind == "sample":
        return SampleConnector()
    if kind in SQL_KINDS:
        return SQLAlchemyConnector(kind=kind, config=config or {}, password=password)
    raise ValueError(f"Unsupported data source kind: {kind!r}")
