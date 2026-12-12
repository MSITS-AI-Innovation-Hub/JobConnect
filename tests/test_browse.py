"""
Tests for browsing open jobs without a resume (jobs/browse.py and GET /jobs).

Uses the synthetic fixture jobs only. The database-paged results are checked against
JobRepository.search(), which applies the same filters and order in Python.
"""

import logging
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jobconnect.api.app import app
from jobconnect.api.services import Services, get_services
from jobconnect.jobs.browse import browse_jobs
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import JobRow
from jobconnect.jobs.places import UNKNOWN_PLACE
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import HashingEmbedder
from jobconnect.matching.rank import JobRecommender


def _ids(jobs):
    return [job.id for job in jobs]


@pytest.fixture(scope="module")
def repository(tmp_path_factory) -> JobRepository:
    repository = JobRepository.from_url(
        f"sqlite:///{tmp_path_factory.mktemp('browse') / 'jobs.db'}")
    ingest(FixtureJobSource(), repository)
    return repository


@pytest.fixture
def fresh_repository(tmp_path) -> JobRepository:
    repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")
    ingest(FixtureJobSource(), repository)
    return repository


@pytest.fixture
def client(repository):
    services = Services(repository=repository,
                        recommender=JobRecommender(repository, HashingEmbedder(),
                                                   refresh_missing=False),
                        matcher=None)
    app.dependency_overrides[get_services] = lambda: services
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestRepositoryPage:
    def test_first_page_is_newest_first_and_counts_all(self, repository):
        everything = repository.search(None, limit=None)
        jobs, total = repository.page(limit=10)

        assert total == len(everything) > 10
        assert _ids(jobs) == _ids(everything)[:10]

    def test_pages_join_up_without_gaps_or_repeats(self, repository):
        seen = []
        for offset in range(0, 40, 7):
            jobs, _ = repository.page(offset=offset, limit=7)
            seen += _ids(jobs)

        assert seen == _ids(repository.search(None, limit=None))

    def test_offset_past_the_end_is_empty(self, repository):
        jobs, total = repository.page(offset=500, limit=10)

        assert jobs == []
        assert total > 0

    @pytest.mark.parametrize("filters", [
        {"keywords": "nurse"},
        {"keywords": "data"},
        {"location": "Jackson"},
        {"location": "Jackson, MS", "include_remote": False},
        {"remote_only": True},
        {"keywords": "nurse", "location": "Hattiesburg"},
    ])
    def test_same_jobs_and_order_as_search(self, repository, filters):
        jobs, total = repository.page(**filters, limit=50)
        expected = repository.search(**filters, limit=None)

        assert _ids(jobs) == _ids(expected)
        assert total == len(expected)

    def test_keyword_in_title_comes_first(self, repository):
        jobs, _ = repository.page("nurse", limit=50)
        in_title = ["nurse" in job.title.lower() for job in jobs]

        assert in_title[0]
        assert in_title == sorted(in_title, reverse=True)

    def test_expired_and_closed_jobs_are_left_out(self, fresh_repository):
        jobs, total = fresh_repository.page(limit=50)
        expired, closed = jobs[0].id, jobs[1].id
        with fresh_repository.session() as session:
            session.get(JobRow, expired).expires_at = (
                datetime.now(timezone.utc) - timedelta(days=1))
            session.get(JobRow, closed).status = "inactive"
            session.commit()

        after, after_total = fresh_repository.page(limit=50)

        assert after_total == total - 2
        assert expired not in _ids(after) and closed not in _ids(after)

    def test_get_many_keeps_the_order_and_skips_unknown_ids(self, repository):
        jobs, _ = repository.page(limit=3)
        wanted = [jobs[2].id, "fixture:NOPE", jobs[0].id]

        assert _ids(repository.get_many(wanted)) == [jobs[2].id, jobs[0].id]
        assert repository.get_many([]) == []

    def test_locations_are_light_tuples_in_browse_order(self, repository):
        rows = repository.locations()

        assert [row[0] for row in rows] == _ids(repository.search(None, limit=None))
        assert all(len(row) == 3 for row in rows)


class TestBrowseJobs:
    def test_no_place_pages_in_the_database(self, repository):
        found = browse_jobs(repository, offset=0, limit=5)

        assert len(found.jobs) == 5
        assert found.total == len(repository.search(None, limit=None))
        assert found.distances == {} and found.warnings == []

    def test_distance_keeps_the_same_jobs_as_matching(self, repository):
        recommender = JobRecommender(repository, HashingEmbedder(), refresh_missing=False)
        expected, expected_miles = recommender._jobs_in_area("Jackson", True, False, 50, [])

        found = browse_jobs(repository, location="Jackson", radius_miles=50, limit=50)

        assert _ids(found.jobs) == _ids(expected)
        assert found.total == len(expected)
        assert found.distances == expected_miles
        assert all(miles <= 50 for miles in found.distances.values())

    def test_keep_filter_pages_in_browse_order(self, repository):
        everything = repository.search(None, limit=None)
        keep = lambda job: job.employment_type == "full-time"  # noqa: E731
        expected = [job for job in everything if keep(job)]

        first = browse_jobs(repository, limit=3, keep=keep)
        second = browse_jobs(repository, offset=3, limit=3, keep=keep)

        assert _ids(first.jobs) + _ids(second.jobs) == _ids(expected)[:6]
        assert first.total == len(expected)
        assert first.hidden == len(everything) - len(expected)

    def test_keep_everything_matches_plain_browse(self, repository):
        plain = browse_jobs(repository, location="Jackson", radius_miles=50, limit=50)
        kept = browse_jobs(repository, location="Jackson", radius_miles=50, limit=50,
                           keep=lambda job: True)

        assert _ids(kept.jobs) == _ids(plain.jobs)
        assert kept.total == plain.total and kept.distances == plain.distances
        assert kept.hidden == 0

    def test_distance_pages_and_reports_miles_for_the_page_only(self, repository):
        everything = browse_jobs(repository, location="Jackson", radius_miles=100, limit=50)
        second = browse_jobs(repository, location="Jackson", radius_miles=100, offset=3,
                             limit=3)

        assert _ids(second.jobs) == _ids(everything.jobs)[3:6]
        assert second.total == everything.total
        assert set(second.distances) <= set(_ids(second.jobs))

    def test_distance_without_remote_jobs(self, repository):
        found = browse_jobs(repository, location="Jackson", radius_miles=200,
                            include_remote=False, limit=50)

        assert found.jobs
        assert all(job.remote_type != "remote" for job in found.jobs)
        assert set(found.distances) == set(_ids(found.jobs))

    def test_zip_code_alone_searches_nearby(self, repository):
        found = browse_jobs(repository, location="39201", include_remote=False, limit=50)

        assert found.jobs
        assert all(job.id in found.distances for job in found.jobs)

    def test_unknown_place_falls_back_to_the_name_with_a_warning(self, repository):
        found = browse_jobs(repository, location="Atlantis", radius_miles=25, limit=50)

        assert found.warnings == [UNKNOWN_PLACE.format(location="Atlantis")]
        assert all(job.remote_type == "remote" for job in found.jobs)

    def test_remote_only_ignores_the_place(self, repository):
        found = browse_jobs(repository, location="Jackson", radius_miles=25,
                            remote_only=True, limit=50)

        assert found.jobs
        assert all(job.remote_type == "remote" for job in found.jobs)
        assert found.distances == {} and found.warnings == []


class TestJobsEndpoint:
    def test_lists_a_page_with_the_total(self, client, repository):
        response = client.get("/jobs", params={"limit": 5})

        assert response.status_code == 200
        body = response.json()
        assert len(body["jobs"]) == 5
        assert body["total"] == len(repository.search(None, limit=None))
        assert body["offset"] == 0 and body["limit"] == 5
        assert body["data_as_of"]
        job = body["jobs"][0]["job"]
        assert job["title"] and job["apply_url"] and job["description"]

    def test_filters_and_distance(self, client):
        response = client.get("/jobs", params={
            "q": "nurse", "location": "Jackson", "radius_miles": 100, "include_remote": False,
        })

        body = response.json()
        assert body["jobs"]
        assert all(item["distance_miles"] is not None for item in body["jobs"])

    def test_job_filters(self, client):
        everything = client.get("/jobs", params={"limit": 50}).json()
        body = client.get("/jobs", params={"limit": 50, "job_types": "full_time",
                                           "stated_only": True}).json()

        assert body["jobs"]
        assert body["total"] + body["hidden_by_filters"] == everything["total"]
        assert all("full_time" in item["job_facts"]["job_types"] for item in body["jobs"])
        assert everything["hidden_by_filters"] == 0

    def test_no_resume_or_sign_in_needed(self, client):
        assert client.get("/jobs").status_code == 200

    @pytest.mark.parametrize("params", [
        {"limit": 0}, {"limit": 51}, {"offset": -1}, {"radius_miles": 0},
        {"radius_miles": 201}, {"q": "x" * 101}, {"location": "x" * 101},
        {"education": "phd"}, {"experience_years": 61}, {"job_types": "weekend"},
    ])
    def test_rejects_bad_parameters(self, client, params):
        assert client.get("/jobs", params=params).status_code == 422

    def test_search_words_are_not_logged(self, client, caplog):
        with caplog.at_level(logging.INFO, logger="jobconnect.api"):
            client.get("/jobs", params={"q": "phlebotomist", "location": "Tupelo"})

        lines = [r.getMessage() for r in caplog.records if r.name == "jobconnect.api"]
        assert any(line.startswith("browse status=ok") for line in lines)
        assert not any("phlebotomist" in line or "Tupelo" in line for line in lines)
