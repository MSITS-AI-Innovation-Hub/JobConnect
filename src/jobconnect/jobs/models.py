"""
Database tables for stored job postings and sync history.

SQLAlchemy keeps this portable: SQLite locally, a managed database on AWS later.
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ACTIVE = "active"
INACTIVE = "inactive"

# Why a job stopped being active
CLOSED_BY_SOURCE = "closed_by_source"
EXPIRED = "expired"
MISSING_FROM_SNAPSHOT = "missing_from_snapshot"

# Source status values that mean the posting is no longer open
CLOSED_SOURCE_STATUSES = {"closed", "filled", "expired", "inactive", "deleted", "cancelled"}


class UTCDateTime(TypeDecorator):
    """Store datetimes as naive UTC and always return them timezone-aware (UTC)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetime given; use timezone-aware UTC datetimes.")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: Optional[datetime], dialect) -> Optional[datetime]:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


class Base(DeclarativeBase):
    pass


class JobRow(Base):
    """One job posting from one source."""

    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("source", "source_job_id", name="uq_source_job"),)

    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    source: Mapped[str] = mapped_column(String(50), index=True)
    source_job_id: Mapped[str] = mapped_column(String(150))

    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[Optional[str]] = mapped_column(String(300))
    location: Mapped[Optional[str]] = mapped_column(String(300))
    description: Mapped[Optional[str]] = mapped_column(Text)
    requirements: Mapped[Optional[str]] = mapped_column(Text)
    soc_code: Mapped[Optional[str]] = mapped_column(String(10), index=True)
    employment_type: Mapped[Optional[str]] = mapped_column(String(20))
    remote_type: Mapped[Optional[str]] = mapped_column(String(20))
    apply_url: Mapped[Optional[str]] = mapped_column(String(1000))
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)

    # Dates reported by the source
    posted_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime)
    updated_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime)
    expires_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime)
    source_status: Mapped[Optional[str]] = mapped_column(String(30))

    # Our own status and freshness tracking
    status: Mapped[str] = mapped_column(String(20), default=ACTIVE, index=True)
    inactive_reason: Mapped[Optional[str]] = mapped_column(String(30))
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_synced_at: Mapped[datetime] = mapped_column(UTCDateTime)
    content_changed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    content_hash: Mapped[str] = mapped_column(String(64))
    # Set when content changes so Milestone 4 knows which embeddings to recompute
    embedding_stale: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class SyncRun(Base):
    """One ingestion run, kept even when it fails."""

    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(50), index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    finished_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime)
    succeeded: Mapped[bool] = mapped_column(Boolean, default=False)
    full_snapshot: Mapped[bool] = mapped_column(Boolean, default=False)
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    deactivated: Mapped[int] = mapped_column(Integer, default=0)
    reactivated: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[Optional[str]] = mapped_column(Text)


class JobEmbedding(Base):
    """
    A stored text embedding for one job and one model.

    ``text_hash`` is the hash of the exact text that was embedded, so a changed posting
    or a different model gets a fresh vector. Vectors are float32 bytes.
    """

    __tablename__ = "job_embeddings"

    job_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    model: Mapped[str] = mapped_column(String(200), primary_key=True)
    text_hash: Mapped[str] = mapped_column(String(64))
    dimensions: Mapped[int] = mapped_column(Integer)
    vector: Mapped[bytes] = mapped_column(LargeBinary)
    computed_at: Mapped[datetime] = mapped_column(UTCDateTime)
