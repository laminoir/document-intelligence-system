"""Database schema and sessions. PostgreSQL holds records, search index, vectors and the job queue."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import lru_cache

from pgvector.sqlalchemy import Vector
from sqlalchemy import (BigInteger, Computed, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, create_engine, text)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSONB, list: JSONB, datetime: DateTime(timezone=True)}


def pk():
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def fk(target, **kw):
    return mapped_column(ForeignKey(target, ondelete="CASCADE"), index=True, **kw)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str]
    role: Mapped[str] = mapped_column(String(16), default="reviewer")  # viewer | reviewer | admin
    created_at: Mapped[datetime] = mapped_column(default=now)


class Document(Base):
    """One uploaded file."""
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = pk()
    filename: Mapped[str]
    stored_name: Mapped[str]
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(8))
    size: Mapped[int] = mapped_column(BigInteger)
    # queued | reading | extracting | done | partial | failed
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    page_count: Mapped[int] = mapped_column(default=0)
    error_code: Mapped[str | None]
    error_message: Mapped[str | None]
    options: Mapped[dict] = mapped_column(default=dict)  # column_map, page_groups
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)
    finished_at: Mapped[datetime | None]


class Page(Base):
    """A PDF page, an image frame or a spreadsheet sheet."""
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("document_id", "number"),)
    id: Mapped[uuid.UUID] = pk()
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    number: Mapped[int]
    label: Mapped[str | None]
    method: Mapped[str | None] = mapped_column(String(8))  # text | ocr | sheet
    text: Mapped[str] = mapped_column(Text, default="")
    lines: Mapped[list] = mapped_column(default=list)
    confidence: Mapped[float | None]
    status: Mapped[str] = mapped_column(String(8), default="pending")  # pending | done | failed
    error: Mapped[str | None]
    ms: Mapped[int | None]


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[uuid.UUID] = pk()
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    segment: Mapped[int]
    page_from: Mapped[int]
    page_to: Mapped[int]
    fields: Mapped[dict] = mapped_column(default=dict)
    line_items: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|passed|needs_review|approved|failed
    extractor: Mapped[str | None]
    version: Mapped[int] = mapped_column(default=1)  # optimistic lock for reviewers
    created_at: Mapped[datetime] = mapped_column(default=now)
    # Typed copies of the checked values, for filtering and matching.
    invoice_number: Mapped[str | None] = mapped_column(index=True)
    invoice_key: Mapped[str | None] = mapped_column(index=True)
    invoice_date: Mapped[date | None] = mapped_column(Date, index=True)
    supplier_name: Mapped[str | None]
    customer_name: Mapped[str | None]
    currency: Mapped[str | None] = mapped_column(String(3))
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    tax: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    total: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), index=True)
    search_text: Mapped[str] = mapped_column(Text, default="")
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('simple', search_text)", persisted=True))
    embedding = mapped_column(Vector(384), nullable=True)
    __table_args__ = (UniqueConstraint("document_id", "segment"), Index("ix_invoices_tsv", "tsv", postgresql_using="gin"))


class Issue(Base):
    __tablename__ = "issues"
    id: Mapped[uuid.UUID] = pk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.id")
    code: Mapped[str] = mapped_column(String(40), index=True)
    category: Mapped[str] = mapped_column(String(12))  # reading | invoice | duplicate
    severity: Mapped[str] = mapped_column(String(8))  # review = needs a person; note = shown only
    field: Mapped[str | None]
    message: Mapped[str]


class Correction(Base):
    __tablename__ = "corrections"
    id: Mapped[uuid.UUID] = pk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.id")
    field: Mapped[str]
    old_value: Mapped[str | None]
    new_value: Mapped[str | None]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=now)


class Event(Base):
    """Processing history and audit log."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID | None] = fk("documents.id")
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    stage: Mapped[str] = mapped_column(String(24))
    message: Mapped[str]
    ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    kind: Mapped[str] = mapped_column(String(12))  # prepare | pages | assemble | extract
    payload: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(8), default="queued")  # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(default=now)
    lease_until: Mapped[datetime | None]
    worker: Mapped[str | None]
    error: Mapped[str | None]
    __table_args__ = (Index("ix_jobs_ready", "status", "kind", "run_after"),)


class AiCache(Base):
    """Saved model answers. A retry or reprocess with the same input does not call the model again."""
    __tablename__ = "ai_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[uuid.UUID | None] = fk("documents.id")  # so deleting a document deletes its answers
    answer: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(default=now)


@lru_cache
def engine():
    return create_engine(settings().database_url, pool_pre_ping=True, pool_size=10)


def session():
    return sessionmaker(engine(), expire_on_commit=False)()


def init_db():
    with engine().begin() as c:
        # Several processes may start together; let one create the schema.
        c.execute(text("select pg_advisory_xact_lock(7291)"))
        c.execute(text("create extension if not exists vector"))
        Base.metadata.create_all(c)
        c.execute(text("create index if not exists ix_invoices_embedding on invoices "
                       "using hnsw (embedding vector_cosine_ops)"))
