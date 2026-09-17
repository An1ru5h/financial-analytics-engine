from datetime import datetime

from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Date,
    DateTime,
    Text,
    JSON,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.base import Base


# ---------------------------------------------------------------------------
# Sample financial dataset (the built-in "Sample Data" source).
# Kept for backwards compatibility and as an always-available fallback.
# ---------------------------------------------------------------------------
class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, nullable=False)
    account = Column(String, index=True, nullable=False)
    department = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    vendor = Column(String, index=True, nullable=False)
    amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")


class Budget(Base):
    __tablename__ = "budgets"

    id = Column(Integer, primary_key=True, index=True)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    account = Column(String, index=True, nullable=False)
    department = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    budget_amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")


# ---------------------------------------------------------------------------
# Platform metadata: tenancy, data sources, semantic layer, history.
# ---------------------------------------------------------------------------
class Organization(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    users = relationship("User", back_populates="organization")
    data_sources = relationship("DataSource", back_populates="organization")
    clients = relationship("Client", back_populates="organization")


class Client(Base):
    """A firm's end client — the tenancy boundary below Organization.

    One Organization (the firm) holds many Clients; DataSource/Dataset/
    SavedAnalysis/ChatMessageRow are scoped to a Client so one firm login
    can serve several clients' books in isolation from each other.
    """

    __tablename__ = "clients"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    organization = relationship("Organization", back_populates="clients")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    firebase_uid = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, index=True)
    name = Column(String)
    role = Column(String, default="owner")
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    organization = relationship("Organization", back_populates="users")


class OrganizationInvite(Base):
    """A pending invitation for a second seat to join an existing Organization."""

    __tablename__ = "organization_invites"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    email = Column(String, index=True, nullable=False)
    token = Column(String, unique=True, index=True, nullable=False)
    role = Column(String, default="member")
    invited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class EmailOtp(Base):
    """A single-use, short-lived sign-in code emailed to a user.

    The code itself is never stored — only a salted hash — so a database leak
    cannot be replayed into a login. Rows are consumed on success and pruned on
    the next request for the same address.
    """

    __tablename__ = "email_otps"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, index=True, nullable=False)
    code_hash = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class DataSource(Base):
    __tablename__ = "data_sources"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    # postgres | mysql | sample | file
    kind = Column(String, nullable=False)
    # Non-secret connection info: {host, port, database, username, sslmode, ...}
    config_json = Column(JSON, default=dict)
    # Fernet-encrypted secret (password / key). Never serialised to clients.
    secret_ciphertext = Column(Text)
    status = Column(String, default="unverified")  # unverified | connected | error
    status_detail = Column(String)
    last_tested_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    organization = relationship("Organization", back_populates="data_sources")
    datasets = relationship("Dataset", back_populates="data_source", cascade="all, delete-orphan")


class Dataset(Base):
    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id"), nullable=False, index=True)
    physical_name = Column(String, nullable=False)  # table / view / file identifier
    display_name = Column(String, nullable=False)
    kind = Column(String, default="table")  # table | view | file
    schema_snapshot_json = Column(JSON, default=dict)  # raw introspection result
    created_at = Column(DateTime, default=datetime.utcnow)

    data_source = relationship("DataSource", back_populates="datasets")
    fields = relationship("Field", back_populates="dataset", cascade="all, delete-orphan")


class Field(Base):
    __tablename__ = "fields"
    __table_args__ = (UniqueConstraint("dataset_id", "name", name="uq_field_dataset_name"),)

    id = Column(Integer, primary_key=True, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id"), nullable=False, index=True)
    name = Column(String, nullable=False)  # physical column name
    data_type = Column(String)  # normalised: string | number | date | boolean
    # dimension | measure | date | identifier | target | ignore
    semantic_role = Column(String, default="dimension")
    display_name = Column(String)
    description = Column(String)

    dataset = relationship("Dataset", back_populates="fields")


class SavedAnalysis(Base):
    __tablename__ = "saved_analyses"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    dataset_id = Column(Integer, ForeignKey("datasets.id"))
    question = Column(Text, nullable=False)
    plan_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)


class ChatMessageRow(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    session_id = Column(String, index=True, default="default")
    role = Column(String, nullable=False)  # user | assistant
    content = Column(Text)
    payload_json = Column(JSON)  # data / plan / audit_metadata for assistant turns
    created_at = Column(DateTime, default=datetime.utcnow)
