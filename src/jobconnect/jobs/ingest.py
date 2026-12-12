"""
Load jobs from a source into the database.

Rules:
- Re-running ingestion never duplicates jobs: (source, source_job_id) is unique.
- A changed posting is updated in place and its embedding is marked stale.
- A bad record is counted as failed and skipped; the rest of the run continues.
- All writes from a run happen in one transaction. If any page fails to fetch, the run is
  rolled back and nothing changes.
- Snapshot policy: jobs missing from a run are marked inactive only when the source
  declares full snapshots, every page was fetched, the run was not incremental, and at
  least one valid job was received. Only that source's jobs are touched. A job whose record
  fails validation is still counted as present, so a format change cannot deactivate it.
- Every run, including failed ones, is recorded in the sync_runs table.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Set

from jobconnect.jobs.models import SyncRun
from jobconnect.jobs.normalize import InvalidJobRecordError, clean_text, normalize_record
from jobconnect.jobs.repository import CREATED, UNCHANGED, UPDATED, JobRepository
from jobconnect.jobs.sources.base import JobSource

logger = logging.getLogger("jobconnect.jobs")


@dataclass
class IngestionReport:
    """
    Counts for one run. For a successful run,
    fetched = created + updated + unchanged + duplicates + failed.
    A failed run is rolled back, so its write counts are all zero.
    """

    source: str
    full_snapshot: bool
    succeeded: bool = False
    fetched: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    duplicates: int = 0
    failed: int = 0
    deactivated: int = 0
    reactivated: int = 0
    error: Optional[str] = None
    failures: List[str] = field(default_factory=list)

    @property
    def accounted(self) -> int:
        return self.created + self.updated + self.unchanged + self.duplicates + self.failed


def ingest(
    source: JobSource,
    repository: JobRepository,
    now: Optional[datetime] = None,
    updated_since: Optional[datetime] = None,
) -> IngestionReport:
    """Fetch every page from ``source`` and store the jobs. Returns the run's counts."""
    started = datetime.now(timezone.utc)
    now = now or started
    report = IngestionReport(source=source.name, full_snapshot=source.full_snapshot)
    seen: Set[str] = set()

    session = repository.session()
    try:
        for page in source.iter_pages(updated_since=updated_since):
            for raw in page.records:
                report.fetched += 1
                try:
                    record = normalize_record(raw, source.name)
                except InvalidJobRecordError as e:
                    report.failed += 1
                    report.failures.append(str(e))
                    # The job is still listed by the source, so it must not be treated
                    # as missing; its stored copy is left as it was
                    raw_id = None
                    if isinstance(raw, dict):
                        raw_id = clean_text(raw.get("source_job_id"), multiline=False)
                    if raw_id:
                        seen.add(raw_id)
                    continue
                if record.source_job_id in seen:
                    report.duplicates += 1  # first occurrence in a run wins
                    continue
                seen.add(record.source_job_id)

                outcome, reactivated = repository.upsert(session, record, now)
                if outcome == CREATED:
                    report.created += 1
                elif outcome == UPDATED:
                    report.updated += 1
                elif outcome == UNCHANGED:
                    report.unchanged += 1
                report.reactivated += int(reactivated)

        # Only a snapshot with at least one valid job can say the others are gone; one made
        # only of broken records would otherwise close every stored job
        valid = report.created + report.updated + report.unchanged
        if source.full_snapshot and updated_since is None and valid:
            report.deactivated = repository.deactivate_missing(session, source.name, seen, now)

        session.commit()
        report.succeeded = True
    except Exception as e:  # any failure rolls back the whole run
        session.rollback()
        # Nothing was saved, so report no writes
        report.created = report.updated = report.unchanged = 0
        report.deactivated = report.reactivated = 0
        report.error = f"{type(e).__name__}: {e}"
        logger.warning("job_sync source=%s failed: %s", source.name, report.error)
    finally:
        session.close()

    _record_run(repository, report, started)
    logger.info(
        "job_sync source=%s ok=%s fetched=%d created=%d updated=%d unchanged=%d "
        "duplicates=%d failed=%d deactivated=%d reactivated=%d",
        report.source, report.succeeded, report.fetched, report.created, report.updated,
        report.unchanged, report.duplicates, report.failed, report.deactivated,
        report.reactivated,
    )
    return report


def _record_run(repository: JobRepository, report: IngestionReport, started: datetime) -> None:
    with repository.session() as session:
        session.add(
            SyncRun(
                source=report.source,
                started_at=started,
                finished_at=datetime.now(timezone.utc),
                succeeded=report.succeeded,
                full_snapshot=report.full_snapshot,
                fetched=report.fetched,
                created=report.created,
                updated=report.updated,
                unchanged=report.unchanged,
                duplicates=report.duplicates,
                failed=report.failed,
                deactivated=report.deactivated,
                reactivated=report.reactivated,
                error=report.error,
            )
        )
        session.commit()
