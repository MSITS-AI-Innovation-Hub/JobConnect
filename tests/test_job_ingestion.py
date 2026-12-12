"""
Tests for job storage, ingestion, the snapshot policy, sources, and search.

Every test uses its own temporary SQLite file; the real jobconnect.db is never touched.
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import pytest
from sqlalchemy import select

from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import (
    ACTIVE,
    CLOSED_BY_SOURCE,
    EXPIRED,
    INACTIVE,
    MISSING_FROM_SNAPSHOT,
    JobRow,
    SyncRun,
)
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.base import JobPage, JobSource, SourceFetchError
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.occupations.onet_loader import default_catalog_dir, load_catalog

FIXTURE_FILE = Path(__file__).parent.parent / "data" / "fixtures" / "sample_jobs.json"
T0 = datetime(2026, 11, 13, 12, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(hours=6)
T2 = T0 + timedelta(hours=12)


class ListSource(JobSource):
    """Test source returning fixed pages; can fail on a given page."""

    def __init__(self, pages, name="testsrc", full_snapshot=True, fail_on_page=None):
        self.pages = pages
        self.name = name
        self.full_snapshot = full_snapshot
        self.fail_on_page = fail_on_page

    def fetch_page(self, cursor=None, updated_since=None):
        index = int(cursor or 0)
        if index == self.fail_on_page:
            raise SourceFetchError("simulated network failure")
        nxt = str(index + 1) if index + 1 < len(self.pages) else None
        return JobPage(records=self.pages[index], next_cursor=nxt)


def job(job_id: str, **fields) -> dict:
    record = {
        "source_job_id": job_id,
        "title": fields.pop("title", f"Analyst {job_id}"),
        "company": "Example Co",
        "location": "Jackson, MS",
        "description": f"Description for {job_id}.",
        "apply_url": f"https://jobs.example.org/{job_id}",
    }
    record.update(fields)
    return record


def source(*records, **kwargs) -> ListSource:
    return ListSource([list(records)], **kwargs)


@pytest.fixture
def repo(tmp_path) -> JobRepository:
    return JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")


def row(repo: JobRepository, source_job_id: str, src: str = "testsrc") -> Optional[JobRow]:
    with repo.session() as session:
        return session.scalar(
            select(JobRow).where(JobRow.source == src, JobRow.source_job_id == source_job_id)
        )


def runs(repo: JobRepository) -> List[SyncRun]:
    with repo.session() as session:
        return list(session.scalars(select(SyncRun).order_by(SyncRun.id)))


class TestIdempotentIngestion:
    def test_first_run_creates(self, repo):
        report = ingest(source(job("A"), job("B")), repo, now=T0)

        assert report.succeeded
        assert (report.created, report.updated, report.unchanged) == (2, 0, 0)
        assert repo.count() == 2

    def test_repeat_run_does_not_duplicate(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        report = ingest(source(job("A"), job("B")), repo, now=T1)

        assert (report.created, report.updated, report.unchanged) == (0, 0, 2)
        assert repo.count() == 2

    def test_unchanged_job_only_moves_last_seen(self, repo):
        ingest(source(job("A")), repo, now=T0)
        with repo.session() as session:
            session.get(JobRow, "testsrc:A").embedding_stale = False
            session.commit()
        ingest(source(job("A")), repo, now=T1)
        stored = row(repo, "A")

        assert stored.first_seen_at == T0
        assert stored.last_seen_at == T1
        assert stored.content_changed_at == T0
        assert stored.embedding_stale is False

    def test_stable_job_id(self, repo):
        ingest(source(job("A")), repo, now=T0)

        assert repo.get("testsrc:A").title == "Analyst A"

    def test_timestamps_are_utc_aware(self, repo):
        ingest(source(job("A", posted_at="2026-11-01T08:00:00-06:00")), repo, now=T0)
        stored = row(repo, "A")

        assert stored.last_seen_at.tzinfo == timezone.utc
        assert stored.posted_at == datetime(2026, 11, 1, 14, tzinfo=timezone.utc)

    def test_count_invariant(self, repo):
        ingest(source(job("A")), repo, now=T0)
        report = ingest(
            source(job("A"), job("B"), job("A"), {"title": "No ID"}, job("C", title="")),
            repo,
            now=T1,
        )

        assert (report.fetched, report.created, report.unchanged) == (5, 1, 1)
        assert (report.duplicates, report.failed) == (1, 2)
        assert report.fetched == report.accounted


class TestUpdates:
    def test_changed_description_updates_in_place(self, repo):
        ingest(source(job("A")), repo, now=T0)
        with repo.session() as session:
            session.get(JobRow, "testsrc:A").embedding_stale = False
            session.commit()

        report = ingest(source(job("A", description="New duties.")), repo, now=T1)
        stored = row(repo, "A")

        assert report.updated == 1
        assert repo.count() == 1
        assert stored.description == "New duties."
        assert stored.content_changed_at == T1
        assert stored.embedding_stale is True
        assert stored.first_seen_at == T0

    def test_formatting_only_change_is_not_an_update(self, repo):
        ingest(source(job("A", description="Analyze data.")), repo, now=T0)
        report = ingest(source(job("A", description="<p>Analyze   data.</p>")), repo, now=T1)

        assert report.unchanged == 1

    def test_stale_embedding_list(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)

        assert repo.stale_embedding_ids() == ["testsrc:A", "testsrc:B"]


class TestSnapshotPolicy:
    def test_missing_job_is_deactivated(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        report = ingest(source(job("A")), repo, now=T1)
        stored = row(repo, "B")

        assert report.deactivated == 1
        assert stored.status == INACTIVE
        assert stored.inactive_reason == MISSING_FROM_SNAPSHOT
        assert stored.last_seen_at == T0

    def test_reappearing_job_is_reactivated(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        ingest(source(job("A")), repo, now=T1)
        report = ingest(source(job("A"), job("B")), repo, now=T2)

        assert report.reactivated == 1
        assert report.updated == 1
        assert row(repo, "B").status == ACTIVE
        assert row(repo, "B").inactive_reason is None

    def test_failed_fetch_changes_nothing(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        failing = ListSource([[job("A", description="Changed.")], [job("C")]], fail_on_page=1)
        report = ingest(failing, repo, now=T1)

        assert not report.succeeded
        assert "simulated network failure" in report.error
        assert (report.created, report.updated, report.deactivated) == (0, 0, 0)
        assert runs(repo)[-1].updated == 0
        assert row(repo, "A").description == "Description for A."
        assert row(repo, "B").status == ACTIVE
        assert row(repo, "C") is None

    def test_empty_snapshot_deactivates_nothing(self, repo):
        ingest(source(job("A")), repo, now=T0)
        report = ingest(ListSource([[]]), repo, now=T1)

        assert report.succeeded
        assert report.deactivated == 0
        assert row(repo, "A").status == ACTIVE

    def test_all_records_invalid_deactivates_nothing(self, repo):
        ingest(source(job("A")), repo, now=T0)
        report = ingest(source({"title": "no id"}), repo, now=T1)

        assert report.failed == 1
        assert row(repo, "A").status == ACTIVE

    def test_only_broken_records_with_ids_deactivate_nothing(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        report = ingest(source({"source_job_id": "B", "title": ""}), repo, now=T1)

        assert report.failed == 1
        assert row(repo, "A").status == ACTIVE

    def test_partial_source_never_deactivates(self, repo):
        ingest(source(job("A"), job("B"), full_snapshot=False), repo, now=T0)
        report = ingest(source(job("A"), full_snapshot=False), repo, now=T1)

        assert report.deactivated == 0
        assert row(repo, "B").status == ACTIVE

    def test_incremental_run_never_deactivates(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        report = ingest(source(job("A")), repo, now=T1, updated_since=T0)

        assert report.deactivated == 0

    def test_other_sources_untouched(self, repo):
        ingest(source(job("X"), name="othersrc"), repo, now=T0)
        ingest(source(job("A"), job("B")), repo, now=T0)
        ingest(source(job("A")), repo, now=T1)

        assert row(repo, "X", src="othersrc").status == ACTIVE

    def test_invalid_record_keeps_stored_job(self, repo):
        """A job still listed by the source but now malformed is not deactivated."""
        ingest(source(job("A"), job("B")), repo, now=T0)
        report = ingest(source(job("A"), job("B", title="")), repo, now=T1)
        stored = row(repo, "B")

        assert report.succeeded
        assert (report.failed, report.deactivated) == (1, 0)
        assert stored.status == ACTIVE
        assert stored.title == "Analyst B"
        assert stored.last_seen_at == T0

    def test_format_change_cannot_mass_deactivate(self, repo):
        ingest(source(job("A"), job("B")), repo, now=T0)
        report = ingest(source(job("A", title=""), job("B", title="")), repo, now=T1)

        assert report.deactivated == 0
        assert repo.count(status=ACTIVE) == 2


class TestSourceStatus:
    def test_closed_by_source(self, repo):
        ingest(source(job("A", status="Filled")), repo, now=T0)
        stored = row(repo, "A")

        assert stored.status == INACTIVE
        assert stored.inactive_reason == CLOSED_BY_SOURCE

    def test_expiry_date_passed(self, repo):
        ingest(source(job("A", expires_at="2026-11-13T00:00:00Z")), repo, now=T0)

        assert row(repo, "A").inactive_reason == EXPIRED

    def test_expiry_in_future_is_active(self, repo):
        ingest(source(job("A", expires_at="2026-12-31")), repo, now=T0)

        assert row(repo, "A").status == ACTIVE

    def test_job_expires_between_runs(self, repo):
        ingest(source(job("A", expires_at="2026-11-13T15:00:00Z")), repo, now=T0)
        report = ingest(source(job("A", expires_at="2026-11-13T15:00:00Z")), repo, now=T1)

        assert report.updated == 1
        assert row(repo, "A").inactive_reason == EXPIRED


    def test_expired_job_leaves_search_before_the_next_sync(self, repo):
        ingest(source(job("A", expires_at="2000-01-02T00:00:00Z"), job("B")), repo,
               now=datetime(1999, 1, 1, tzinfo=timezone.utc))

        assert row(repo, "A").status == ACTIVE  # not re-synced since it passed its date
        assert [j.id for j in repo.search(None, limit=None)] == ["testsrc:B"]


class TestSyncRuns:
    def test_successful_and_failed_runs_recorded(self, repo):
        ingest(source(job("A")), repo, now=T0)
        ingest(ListSource([[job("A")]], fail_on_page=0), repo, now=T1)
        recorded = runs(repo)

        assert [r.succeeded for r in recorded] == [True, False]
        assert recorded[0].created == 1
        assert "simulated" in recorded[1].error

    def test_last_successful_sync(self, repo):
        assert repo.last_successful_sync("testsrc") is None
        ingest(source(job("A")), repo, now=T0)
        ingest(ListSource([[job("A")]], fail_on_page=0), repo, now=T1)

        assert repo.last_successful_sync("testsrc").succeeded


class TestFixtureSource:
    def test_pages_cover_every_record(self):
        records = json.loads(FIXTURE_FILE.read_text())
        src = FixtureJobSource(FIXTURE_FILE, page_size=7)
        pages = list(src.iter_pages())

        assert len(pages) == -(-len(records) // 7)
        assert sum(len(p.records) for p in pages) == len(records)

    def test_ingest_fixture(self, repo):
        report = ingest(FixtureJobSource(FIXTURE_FILE), repo, now=T0)

        assert report.succeeded and report.failed == 0
        assert report.created == repo.count("fixture") >= 30
        assert repo.get("fixture:MS-DE-036").status == INACTIVE  # closed in the fixture
        assert all(j.is_synthetic for j in repo.search(limit=100))

    def test_missing_file_fails_cleanly(self, repo, tmp_path):
        report = ingest(FixtureJobSource(tmp_path / "missing.json"), repo, now=T0)

        assert not report.succeeded
        assert "Cannot read fixture file" in report.error

    def test_non_list_file_fails_cleanly(self, repo, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text('{"jobs": []}')

        assert "JSON list" in ingest(FixtureJobSource(bad), repo, now=T0).error

    @pytest.mark.skipif(
        not (default_catalog_dir() / "occupation_data.csv").is_file(),
        reason="full O*NET catalog not downloaded (python scripts/load_onet.py)",
    )
    def test_fixture_soc_codes_exist_in_onet(self):
        catalog = load_catalog()
        codes = {j["soc_code"] for j in json.loads(FIXTURE_FILE.read_text()) if j["soc_code"]}

        assert codes and all(code in catalog for code in codes)


class TestSearch:
    @pytest.fixture
    def loaded(self, repo):
        ingest(
            source(
                job("DA", title="Data Analyst", location="Jackson, MS",
                    posted_at="2026-11-01", remote_type="on-site"),
                job("DS", title="Data Scientist", location="Oxford, MS",
                    posted_at="2026-11-05", remote_type="remote"),
                job("RN", title="Registered Nurse", location="Hattiesburg, MS",
                    description="Patient care using data from health records."),
                job("TD", title="Truck Driver", location="Meridian, MS", status="closed"),
                job("PCT", title="100% Remote Analyst", location="Biloxi, MS"),
            ),
            repo,
            now=T0,
        )
        return repo

    def _titles(self, jobs):
        return [j.title for j in jobs]

    def test_keyword_title_hits_first(self, loaded):
        titles = self._titles(loaded.search("data"))

        assert titles[:2] == ["Data Scientist", "Data Analyst"]  # newest first among title hits
        assert "Registered Nurse" in titles  # description hit, ranked after

    def test_multiple_keywords_match_any(self, loaded):
        titles = self._titles(loaded.search(["data analyst", "nurse"]))

        assert set(titles) == {"Data Analyst", "Registered Nurse"}

    def test_location_includes_remote_by_default(self, loaded):
        titles = self._titles(loaded.search("data", location="jackson"))

        assert set(titles) == {"Data Analyst", "Data Scientist"}

    @pytest.mark.parametrize("typed", ["Jackson MS", "Jackson, Mississippi", "jackson, ms"])
    def test_location_with_state(self, loaded, typed):
        titles = self._titles(loaded.search("data", location=typed, include_remote=False))

        assert titles == ["Data Analyst"]

    def test_location_without_remote(self, loaded):
        titles = self._titles(loaded.search("data", location="Jackson", include_remote=False))

        assert titles == ["Data Analyst"]

    def test_remote_only(self, loaded):
        assert self._titles(loaded.search(remote_only=True)) == ["Data Scientist"]

    def test_inactive_jobs_hidden_by_default(self, loaded):
        assert loaded.search("truck") == []
        assert self._titles(loaded.search("truck", include_inactive=True)) == ["Truck Driver"]

    def test_like_wildcards_are_literal(self, loaded):
        assert self._titles(loaded.search("100%")) == ["100% Remote Analyst"]
        assert loaded.search("_ata") == []

    def test_soc_code_filter(self, repo):
        ingest(source(job("A", soc_code="15-2051.00"), job("B")), repo, now=T0)

        assert [j.id for j in repo.search(soc_codes=["15-2051.00"])] == ["testsrc:A"]

    def test_limit_and_empty_keywords(self, loaded):
        assert len(loaded.search(limit=2)) == 2
        assert len(loaded.search(["", "  "])) == 4

    def test_posting_fields(self, loaded):
        posting = loaded.get("testsrc:DS")

        assert posting.remote_type == "remote"
        assert posting.status == ACTIVE
        assert posting.apply_url == "https://jobs.example.org/DS"
        assert posting.last_seen_at == T0


def test_importing_job_modules_creates_no_database(tmp_path):
    """No engine or database file is created at import time."""
    src = Path(__file__).parent.parent / "src"
    code = (
        "import jobconnect.jobs.ingest, jobconnect.jobs.repository, "
        "jobconnect.jobs.sources.fixture_source, jobconnect.jobs.sources.mdes_wings"
    )
    env = {**os.environ, "PYTHONPATH": str(src)}
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, check=True)

    assert list(tmp_path.iterdir()) == []
