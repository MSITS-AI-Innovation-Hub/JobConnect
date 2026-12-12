"""
Store and search job postings.

Nothing is created at import time; call JobRepository.from_url() to open (and create) the
database. Upsert and deactivation take an explicit session so ingestion can run them in
one transaction.
"""

import re
from datetime import datetime, timezone
from typing import Iterable, List, Optional, Sequence, Set, Tuple, Union

from sqlalchemy import Engine, Select, case, create_engine, event, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from jobconnect.api.schemas import JobPosting
from jobconnect.config import settings
from jobconnect.jobs.models import (
    ACTIVE,
    CLOSED_BY_SOURCE,
    CLOSED_SOURCE_STATUSES,
    EXPIRED,
    INACTIVE,
    MISSING_FROM_SNAPSHOT,
    Base,
    JobRow,
    SyncRun,
)
from jobconnect.jobs.normalize import CONTENT_FIELDS, JobRecord

CREATED = "created"
UPDATED = "updated"
UNCHANGED = "unchanged"


def job_id(source: str, source_job_id: str) -> str:
    """Stable ID for a job, derived from where it came from."""
    return f"{source}:{source_job_id}"


def status_for(record: JobRecord, now: datetime) -> Tuple[str, Optional[str]]:
    """Decide whether a job is open, based only on what the source reports."""
    if record.source_status in CLOSED_SOURCE_STATUSES:
        return INACTIVE, CLOSED_BY_SOURCE
    if record.expires_at is not None and record.expires_at <= now:
        return INACTIVE, EXPIRED
    return ACTIVE, None


# A state name or code typed after the city ("Jackson MS", "Jackson, Mississippi")
_STATE_SUFFIX_RE = re.compile(r"[\s,]+(?:MS|Miss\.?|Mississippi)\.?$", re.IGNORECASE)


def location_term(location: str) -> str:
    """
    The part of a typed location to look for in job locations: the city, without a state.
    Job locations read "Jackson, MS", so "Jackson MS" or "Jackson, Mississippi" would
    otherwise match nothing.
    """
    term = _STATE_SUFFIX_RE.sub("", location.strip())
    return term.split(",")[0].strip() or location.strip()


def _terms(keywords: Union[str, Sequence[str], None]) -> List[str]:
    if isinstance(keywords, str):
        keywords = [keywords]
    return [k.strip() for k in (keywords or []) if k and k.strip()]


def _filtered(
    stmt: Select,
    terms: Sequence[str],
    location: Optional[str] = None,
    include_remote: bool = True,
    remote_only: bool = False,
    soc_codes: Optional[Iterable[str]] = None,
    include_inactive: bool = False,
) -> Select:
    """Add the search filters (see JobRepository.search) to a select over JobRow."""
    if not include_inactive:
        # A job past its closing date is left out even before the next sync marks it
        stmt = stmt.where(
            JobRow.status == ACTIVE,
            or_(JobRow.expires_at.is_(None), JobRow.expires_at > datetime.now(timezone.utc)),
        )
    if terms:
        stmt = stmt.where(
            or_(
                *(
                    column.icontains(term, autoescape=True)
                    for term in terms
                    for column in (JobRow.title, JobRow.description, JobRow.requirements)
                )
            )
        )
    if remote_only:
        stmt = stmt.where(JobRow.remote_type == "remote")
    elif location and location.strip():
        in_location = JobRow.location.icontains(location_term(location), autoescape=True)
        stmt = stmt.where(
            or_(in_location, JobRow.remote_type == "remote") if include_remote else in_location
        )
    if soc_codes is not None:
        stmt = stmt.where(JobRow.soc_code.in_(list(soc_codes)))
    return stmt


def _newest_first(stmt: Select, terms: Sequence[str]) -> Select:
    """Keyword in the title first, then the newest posting (undated last), then by id."""
    order = []
    if terms:
        title_hit = or_(*(JobRow.title.icontains(t, autoescape=True) for t in terms))
        order.append(case((title_hit, 0), else_=1))
    return stmt.order_by(*order, JobRow.posted_at.desc().nulls_last(), JobRow.id)


def _sqlite_settings(dbapi_connection, _record) -> None:
    """Wait for a lock instead of failing at once, and let reads run during a write."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.close()


def to_posting(row: JobRow) -> JobPosting:
    return JobPosting(
        id=row.id,
        title=row.title,
        company=row.company,
        location=row.location,
        description=row.description,
        requirements=row.requirements,
        apply_url=row.apply_url,
        posted_at=row.posted_at,
        source=row.source,
        soc_code=row.soc_code,
        employment_type=row.employment_type,
        remote_type=row.remote_type,
        status=row.status,
        last_seen_at=row.last_seen_at,
        is_synthetic=row.is_synthetic,
    )


class JobRepository:
    """Access to the job database."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    @classmethod
    def from_url(cls, database_url: Optional[str] = None) -> "JobRepository":
        """Open the database (settings.database_url by default) and create missing tables."""
        url = database_url or settings.database_url
        # A pooled connection can be dropped by the server (an RDS restart or maintenance);
        # checking it first stops the next request from failing
        engine = create_engine(url, pool_pre_ping=True)
        if url.startswith("sqlite") and url not in ("sqlite://", "sqlite:///:memory:"):
            event.listen(engine, "connect", _sqlite_settings)
        Base.metadata.create_all(engine)
        return cls(engine)

    def session(self) -> Session:
        return self._sessions()

    # -- writes (called by ingestion inside one transaction) ------------------

    @staticmethod
    def upsert(session: Session, record: JobRecord, now: datetime) -> Tuple[str, bool]:
        """
        Insert or update one job. Returns (outcome, reactivated).

        Only content changes mark the embedding stale; seeing an unchanged job just moves
        its last_seen_at forward.
        """
        row = session.scalar(
            select(JobRow).where(
                JobRow.source == record.source, JobRow.source_job_id == record.source_job_id
            )
        )
        status, reason = status_for(record, now)
        content_hash = record.content_hash()

        if row is None:
            row = JobRow(
                id=job_id(record.source, record.source_job_id),
                source=record.source,
                source_job_id=record.source_job_id,
                is_synthetic=record.is_synthetic,
                status=status,
                inactive_reason=reason,
                first_seen_at=now,
                last_seen_at=now,
                last_synced_at=now,
                content_changed_at=now,
                content_hash=content_hash,
                embedding_stale=True,
            )
            for field in CONTENT_FIELDS:
                setattr(row, field, getattr(record, field))
            session.add(row)
            return CREATED, False

        content_changed = row.content_hash != content_hash
        status_changed = (row.status, row.inactive_reason) != (status, reason)
        reactivated = row.status == INACTIVE and status == ACTIVE

        if content_changed:
            for field in CONTENT_FIELDS:
                setattr(row, field, getattr(record, field))
            row.is_synthetic = record.is_synthetic
            row.content_hash = content_hash
            row.content_changed_at = now
            row.embedding_stale = True
        row.status = status
        row.inactive_reason = reason
        row.last_seen_at = now
        row.last_synced_at = now

        outcome = UPDATED if content_changed or status_changed else UNCHANGED
        return outcome, reactivated

    @staticmethod
    def deactivate_missing(
        session: Session, source: str, seen_ids: Set[str], now: datetime
    ) -> int:
        """Mark this source's active jobs that were not in the latest full snapshot."""
        rows = session.scalars(
            select(JobRow).where(JobRow.source == source, JobRow.status == ACTIVE)
        ).all()
        count = 0
        for row in rows:
            if row.source_job_id not in seen_ids:
                row.status = INACTIVE
                row.inactive_reason = MISSING_FROM_SNAPSHOT
                row.last_synced_at = now
                count += 1
        return count

    def retire_source(self, source: str) -> int:
        """Mark every active job of a source inactive (e.g. samples once real jobs load)."""
        now = datetime.now(timezone.utc)
        with self.session() as session, session.begin():
            count = self.deactivate_missing(session, source, set(), now)
        return count

    # -- reads -----------------------------------------------------------------

    def get(self, job_id_value: str) -> Optional[JobPosting]:
        with self.session() as session:
            row = session.get(JobRow, job_id_value)
            return to_posting(row) if row else None

    def count(self, source: Optional[str] = None, status: Optional[str] = None) -> int:
        stmt = select(func.count()).select_from(JobRow)
        if source:
            stmt = stmt.where(JobRow.source == source)
        if status:
            stmt = stmt.where(JobRow.status == status)
        with self.session() as session:
            return session.scalar(stmt) or 0

    def stale_embedding_ids(self) -> List[str]:
        """Active jobs whose embeddings need (re)computing."""
        stmt = select(JobRow.id).where(JobRow.embedding_stale, JobRow.status == ACTIVE)
        with self.session() as session:
            return list(session.scalars(stmt.order_by(JobRow.id)))

    def last_successful_sync(self, source: Optional[str] = None) -> Optional[SyncRun]:
        """The latest successful sync of this source, or of any source when None."""
        stmt = select(SyncRun).where(SyncRun.succeeded)
        if source:
            stmt = stmt.where(SyncRun.source == source)
        stmt = stmt.order_by(SyncRun.finished_at.desc(), SyncRun.id.desc()).limit(1)
        with self.session() as session:
            return session.scalar(stmt)

    def search(
        self,
        keywords: Union[str, Sequence[str], None] = None,
        location: Optional[str] = None,
        include_remote: bool = True,
        remote_only: bool = False,
        soc_codes: Optional[Iterable[str]] = None,
        include_inactive: bool = False,
        limit: Optional[int] = 50,
    ) -> List[JobPosting]:
        """
        Find stored jobs by keyword and location, like the MDES job search.

        A job matches if any keyword appears in its title, description, or requirements.
        Jobs with a keyword in the title come first, then the most recently posted.
        Remote jobs are included for any location unless include_remote is False.
        ``limit=None`` returns every match.
        """
        terms = _terms(keywords)
        stmt = _filtered(select(JobRow), terms, location, include_remote, remote_only,
                         soc_codes, include_inactive)
        with self.session() as session:
            rows = list(session.scalars(stmt))

        lowered = [t.lower() for t in terms]

        def sort_key(row: JobRow):
            title_hit = any(t in row.title.lower() for t in lowered)
            posted = row.posted_at.timestamp() if row.posted_at else 0.0
            return (not title_hit, -posted, row.id)

        rows.sort(key=sort_key)
        if limit is not None:
            rows = rows[:limit]
        return [to_posting(row) for row in rows]

    def page(
        self,
        keywords: Union[str, Sequence[str], None] = None,
        location: Optional[str] = None,
        include_remote: bool = True,
        remote_only: bool = False,
        offset: int = 0,
        limit: int = 20,
    ) -> Tuple[List[JobPosting], int]:
        """
        One page of open jobs and how many match in all, for browsing without a resume.

        Same filters and order as search(), but sorted, paged, and counted in the database,
        so a page never loads every job.
        """
        terms = _terms(keywords)
        stmt = _filtered(select(JobRow), terms, location, include_remote, remote_only)
        with self.session() as session:
            total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            rows = session.scalars(_newest_first(stmt, terms).offset(offset).limit(limit))
            return [to_posting(row) for row in rows], total

    def locations(
        self, keywords: Union[str, Sequence[str], None] = None
    ) -> List[Tuple[str, Optional[str], Optional[str]]]:
        """
        (id, location, remote_type) of every open job with these keywords, in browse order.

        Only three short columns, so all of them can be filtered by distance cheaply.
        """
        terms = _terms(keywords)
        stmt = _filtered(select(JobRow.id, JobRow.location, JobRow.remote_type), terms)
        with self.session() as session:
            return [tuple(row) for row in session.execute(_newest_first(stmt, terms))]

    def get_many(self, ids: Sequence[str]) -> List[JobPosting]:
        """These jobs, in the order given (ids that do not exist are left out)."""
        if not ids:
            return []
        with self.session() as session:
            rows = {row.id: row for row in
                    session.scalars(select(JobRow).where(JobRow.id.in_(list(ids))))}
            return [to_posting(rows[i]) for i in ids if i in rows]
