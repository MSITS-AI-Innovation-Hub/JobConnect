"""
The main flows on PostgreSQL (the shared database used on AWS), not only SQLite.

Skipped unless JOBCONNECT_TEST_POSTGRES_URL points at an empty test database, e.g.:

    docker run -d --name jobconnect-pg-test -e POSTGRES_PASSWORD=localtestonly \\
        -e POSTGRES_DB=jobconnect -p 127.0.0.1:55432:5432 postgres:16-alpine
    export JOBCONNECT_TEST_POSTGRES_URL=\\
        postgresql+psycopg://postgres:localtestonly@127.0.0.1:55432/jobconnect
    pytest tests/test_postgres.py

Every table is dropped and created again for each test, so never point it at real data.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jobconnect.accounts.file_store import LocalFileStore
from jobconnect.accounts.repository import AccountRepository
from jobconnect.api.app import app
from jobconnect.api.services import Services, get_services
from jobconnect.config import settings
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import Base
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import HashingEmbedder, refresh_job_embeddings
from jobconnect.matching.rank import JobRecommender
from tests.test_accounts import NURSE, SECRET, fake_verifier

URL = os.environ.get("JOBCONNECT_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="JOBCONNECT_TEST_POSTGRES_URL is not set")


@pytest.fixture
def services(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "accounts_enabled", True)
    monkeypatch.setattr(settings, "session_secret", SECRET)
    repository = JobRepository.from_url(URL)
    Base.metadata.drop_all(repository.engine)
    Base.metadata.create_all(repository.engine)
    ingest(FixtureJobSource(), repository)
    embedder = HashingEmbedder()
    refresh_job_embeddings(repository, embedder)
    yield Services(
        repository=repository,
        recommender=JobRecommender(repository, embedder, refresh_missing=False),
        accounts=AccountRepository(repository.engine),
        file_store=LocalFileStore(tmp_path / "resumes"),
        google_verifier=fake_verifier,
    )
    repository.engine.dispose()


@pytest.fixture
def client(services):
    app.dependency_overrides[get_services] = lambda: services
    yield TestClient(app)
    app.dependency_overrides.clear()


def _headers(client):
    response = client.post("/auth/google", json={"credential": "good-google-token"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_jobs_sync_twice_and_rank(services, client):
    # A second sync (another task starting) changes nothing
    ingest(FixtureJobSource(), services.repository)
    assert services.repository.count(status="active") == 35
    response = client.post("/recommendations", files={"file": ("n.txt", NURSE)},
                           data={"location": "Jackson", "radius_miles": "100",
                                 "max_results": "20"})
    assert response.status_code == 200, response.text
    matches = response.json()["matches"]
    assert matches and any(m["distance_miles"] for m in matches)
    assert services.repository.search("nurse", location="hattiesburg")


def test_account_flow(services, client):
    headers = _headers(client)
    stored = client.put("/me/resume", headers=headers, files={"file": ("n.txt", NURSE)})
    assert stored.status_code == 200, stored.text
    again = client.put("/me/resume", headers=headers, files={"file": ("n.txt", NURSE)})
    assert again.json()["reused"] is True
    assert client.get("/me/recommendations", headers=headers).status_code == 200
    prefs = {"digest_opt_in": True, "digest_location": "Jackson",
             "digest_include_remote": True, "digest_remote_only": False}
    assert client.put("/me/preferences", headers=headers, json=prefs).status_code == 200

    job = "fixture:MS-RN-006"
    saved = client.put(f"/me/saved-jobs/{job}", headers=headers,
                       json={"status": "applied", "note": "Called", "score": 0.8})
    assert saved.status_code == 200, saved.text
    assert client.get("/me/saved-jobs", headers=headers).json()["jobs"][0]["note"] == "Called"

    user_id = client.get("/me", headers=headers).json()["user"]["id"]
    accounts = services.accounts
    assert [u.id for u in accounts.digest_users()] == [user_id]
    week_ago = datetime.now(timezone.utc) - timedelta(days=6)
    assert accounts.claim_digest(user_id, week_ago) is True
    assert accounts.claim_digest(user_id, week_ago) is False  # only one run can claim it
    accounts.record_digest(user_id, [job])
    assert accounts.sent_job_ids(user_id) == {job}

    assert client.delete("/me", headers=headers).status_code == 204
    assert accounts.get_user(user_id) is None
    assert accounts.saved_jobs(user_id) == []
    assert accounts.sent_job_ids(user_id) == set()


def test_long_values_fit_the_columns(client):
    headers = _headers(client)
    name = "résumé " + "x" * 240 + ".txt"  # cut to 255 characters for the filename column
    stored = client.put("/me/resume", headers=headers, files={"file": (name, NURSE)})
    assert stored.status_code == 200, stored.text
    note = "n" * 1000
    response = client.put("/me/saved-jobs/fixture:MS-RN-006", headers=headers,
                          json={"note": note})
    assert response.status_code == 200, response.text


def test_dropped_connections_are_replaced(services):
    """After the server ends the pooled connection (as an RDS restart does), the next use works."""
    import psycopg
    from sqlalchemy import text

    engine = services.repository.engine
    with engine.connect() as connection:
        pid = connection.execute(text("select pg_backend_pid()")).scalar()
    # End that exact pooled connection from a separate, unpooled connection
    plain = URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(plain, autocommit=True) as admin:
        assert admin.execute("select pg_terminate_backend(%s)", (pid,)).fetchone()[0]
    assert services.repository.count(status="active") == 35
