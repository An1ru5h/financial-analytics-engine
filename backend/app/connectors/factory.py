from app.connectors.app_table_connector import AppTableConnector
from app.connectors.base import SourceConnector
from app.connectors.sample_connector import SampleConnector
from app.connectors.sqlalchemy_connector import SQLAlchemyConnector
from app.core.crypto import decrypt
from app.db import models

# "sqlite" is supported by the connector but intentionally NOT user-creatable
# through the API (see app/api/sources.py) — it points at a server-side file.
SQL_KINDS = ("postgres", "postgresql", "mysql", "sqlite")
SUPPORTED_KINDS = ("postgres", "postgresql", "mysql", "sample")


def get_connector(data_source: "models.DataSource") -> SourceConnector:
    kind = (data_source.kind or "").lower()
    if kind == "sample":
        return SampleConnector()
    if kind == "file":
        return AppTableConnector((data_source.config_json or {}).get("physical_name"))
    if kind in SQL_KINDS:
        password = decrypt(data_source.secret_ciphertext)
        return SQLAlchemyConnector(kind=kind, config=data_source.config_json or {}, password=password)
    raise ValueError(f"Unsupported data source kind: {data_source.kind!r}")


def connector_from_params(kind: str, config: dict, password: str | None) -> SourceConnector:
    """Build a connector directly from request params (used by the pre-save test)."""
    kind = (kind or "").lower()
    if kind == "sample":
        return SampleConnector()
    if kind in SQL_KINDS:
        return SQLAlchemyConnector(kind=kind, config=config or {}, password=password)
    raise ValueError(f"Unsupported data source kind: {kind!r}")
