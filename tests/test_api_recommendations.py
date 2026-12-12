"""
Integration tests for the recommendation, job, and status endpoints.

Every test injects its own services (a temporary SQLite file, HashingEmbedder, and the
O*NET excerpt), so no test reads .env choices, downloads a model, or calls Bedrock.
"""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import jobconnect.api.app as app_module
import jobconnect.api.services as services_module
from jobconnect.api.app import app
from jobconnect.api.schemas import RecommendationResponse
from jobconnect.api.services import Services, build_services, get_services
from jobconnect.config import settings
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import HashingEmbedder, refresh_job_embeddings
from jobconnect.matching.rank import JobRecommender
from jobconnect.occupations.occupation_search import OccupationMatcher
from jobconnect.occupations.onet_loader import CatalogNotFoundError, load_catalog

ROOT = Path(__file__).parent.parent
FIXTURES_DIR = ROOT / "data" / "fixtures"
NURSE_RESUME = (FIXTURES_DIR / "sample_resume_nurse.txt").read_bytes()
SAMPLE_RESPONSE = ROOT / "docs" / "sample_recommendation_response.json"


class FailingQueryEmbedder(HashingEmbedder):
    """Job vectors work; the resume vector fails like an expired Bedrock key."""

    def embed_query(self, texts):
        raise TimeoutError("simulated")


def _services(tmp_path, embedder=None, with_vectors=True, with_matcher=True) -> Services:
    repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")
    ingest(FixtureJobSource(), repository)
    embedder = embedder or HashingEmbedder()
    if with_vectors:
        refresh_job_embeddings(repository, embedder)
    matcher = (OccupationMatcher(load_catalog(FIXTURES_DIR / "onet_excerpt"))
               if with_matcher else None)
    return Services(
        repository=repository,
        recommender=JobRecommender(repository, embedder, refresh_missing=False),
        matcher=matcher,
    )


@pytest.fixture
def use_services():
    """Call with built services to route the API to them for one test."""

    def install(services: Services) -> TestClient:
        app.dependency_overrides[get_services] = lambda: services
        return TestClient(app)

    yield install
    app.dependency_overrides.clear()


@pytest.fixture(scope="module")
def shared_services(tmp_path_factory) -> Services:
    """One database for the tests that only read."""
    return _services(tmp_path_factory.mktemp("api"))


@pytest.fixture
def client(shared_services, use_services) -> TestClient:
    return use_services(shared_services)


def _recommend(client, data=None, filename="resume.txt", content=NURSE_RESUME):
    return client.post("/recommendations", files={"file": (filename, content)}, data=data or {})


class TestUploadRecommendations:
    def test_five_ranked_jobs_with_evidence(self, client):
        response = _recommend(client)
        assert response.status_code == 200
        body = response.json()
        assert len(body["matches"]) == 5
        assert body["matches"][0]["job"]["id"] == "fixture:MS-RN-006"
        scores = [m["score"] for m in body["matches"]]
        assert scores == sorted(scores, reverse=True)
        top = body["matches"][0]
        assert top["explanation"]
        assert "BLS" in top["matched_skills"]
        assert {c["status"] for c in top["requirement_checks"]} <= {"met", "not_met",
                                                                    "not_found"}

    def test_source_attribution_and_timestamps(self, client):
        body = _recommend(client).json()
        assert body["data_as_of"] is not None
        for match in body["matches"]:
            job = match["job"]
            assert job["source"] == "fixture"
            assert job["is_synthetic"] is True
            assert job["last_seen_at"] is not None
        assert "not a hiring" in body["notice"].lower() or body["notice"]

    def test_profile_and_occupations_returned(self, client):
        body = _recommend(client).json()
        assert "Patient care" in body["profile"]["skills"]
        assert body["occupations"][0]["code"] == "29-1141.00"
        assert body["embedding_model"] == "hashing-bow-v1"
        assert body["ranker_version"]

    def test_max_results(self, client):
        assert len(_recommend(client, {"max_results": "2"}).json()["matches"]) == 2

    @pytest.mark.parametrize("value", ["0", "51", "lots"])
    def test_invalid_max_results(self, client, value):
        assert _recommend(client, {"max_results": value}).status_code == 422

    def test_location_filter_keeps_remote_jobs(self, client):
        body = _recommend(client, {"location": "Jackson", "max_results": "20"}).json()
        assert body["matches"]
        for match in body["matches"]:
            job = match["job"]
            assert "jackson" in (job["location"] or "").lower() or job["remote_type"] == "remote"

    def test_location_without_remote(self, client):
        body = _recommend(client, {"location": "Jackson", "include_remote": "false",
                                   "max_results": "20"}).json()
        assert all("jackson" in (m["job"]["location"] or "").lower() for m in body["matches"])

    def test_remote_only(self, client):
        body = _recommend(client, {"remote_only": "true", "max_results": "20"}).json()
        assert body["matches"]
        assert all(m["job"]["remote_type"] == "remote" for m in body["matches"])

    def test_no_jobs_for_location(self, client):
        body = _recommend(client, {"location": "Nowhereville",
                                   "include_remote": "false"}).json()
        assert body["matches"] == []
        assert any("No active jobs" in w for w in body["warnings"])

    @pytest.mark.parametrize(
        "filename, content, status, code",
        [("resume.doc", b"old word file", 415, "unsupported_file_type"),
         ("resume.exe", b"MZ", 415, "unsupported_file_type"),
         ("resume.txt", b"", 422, "empty_file"),
         ("resume.pdf", b"not a pdf", 415, "content_mismatch")],
    )
    def test_upload_errors_use_the_shared_codes(self, client, filename, content, status, code):
        response = _recommend(client, filename=filename, content=content)
        assert response.status_code == status
        assert response.json()["detail"]["code"] == code

    def test_missing_file(self, client):
        assert client.post("/recommendations", data={"max_results": "5"}).status_code == 422

    def test_logs_contain_no_resume_content(self, client, caplog):
        with caplog.at_level(logging.INFO, logger="jobconnect.api"):
            _recommend(client, filename="taylor_brooks_resume.txt")
        logged = " ".join(r.getMessage() for r in caplog.records)
        assert "recommend status=ok" in logged
        assert "matches=5" in logged
        for private in ("Taylor", "Brooks", "taylor_brooks", "Patient care"):
            assert private not in logged


class TestDegradedService:
    def test_embedding_failure_still_returns_jobs(self, tmp_path, use_services):
        client = use_services(_services(tmp_path, embedder=FailingQueryEmbedder()))
        body = _recommend(client).json()
        assert len(body["matches"]) == 5
        assert all(m["semantic_similarity"] is None for m in body["matches"])
        assert any("meaning score is unavailable" in w for w in body["warnings"])

    def test_jobs_without_vectors_are_not_embedded_in_the_request(self, tmp_path, use_services):
        services = _services(tmp_path, with_vectors=False)
        body = _recommend(use_services(services)).json()
        assert all(m["semantic_similarity"] is None for m in body["matches"])
        assert any("no meaning vector" in w for w in body["warnings"])

    def test_without_occupation_catalog(self, tmp_path, use_services):
        body = _recommend(use_services(_services(tmp_path, with_matcher=False))).json()
        assert body["occupations"] == []
        assert any("Occupation matching was not available" in w for w in body["warnings"])
        assert body["matches"][0]["job"]["id"] == "fixture:MS-RN-006"


class TestSearchWords:
    def _text(self, match):
        job = match["job"]
        return " ".join([job["title"], job["description"] or "", job["requirements"] or ""])

    def test_upload_ranks_only_jobs_with_the_words(self, client):
        everything = _recommend(client, {"max_results": "50"}).json()
        body = _recommend(client, {"q": "forklift", "max_results": "50"}).json()

        assert 0 < body["total_jobs_searched"] < everything["total_jobs_searched"]
        assert all("forklift" in self._text(m).lower() for m in body["matches"])

    def test_profile_ranking_keeps_the_order_within_the_words(self, client):
        profile = _recommend(client).json()["profile"]
        everything = client.post("/recommendations/profile",
                                 json={"profile": profile, "max_results": 50}).json()
        narrowed = client.post("/recommendations/profile",
                               json={"profile": profile, "q": "nurse", "max_results": 50}).json()

        kept = [m["job"]["id"] for m in narrowed["matches"]]
        assert kept
        assert kept == [m["job"]["id"] for m in everything["matches"] if m["job"]["id"] in kept]

    def test_no_job_with_the_words(self, client):
        body = _recommend(client, {"q": "zzqx-not-a-word"}).json()

        assert body["matches"] == []
        assert "No open jobs match the search words" in body["warnings"][0]

    def test_words_too_long(self, client):
        assert _recommend(client, {"q": "x" * 101}).status_code == 422


class TestJobFilters:
    def test_upload_hides_jobs_asking_for_more(self, client):
        everything = _recommend(client, {"max_results": "50"}).json()
        body = _recommend(client, {"max_results": "50", "experience_years": "1",
                                   "education": "high_school"}).json()

        assert body["hidden_by_filters"] > 0
        assert (body["total_jobs_searched"]
                == everything["total_jobs_searched"] - body["hidden_by_filters"])
        for match in body["matches"]:
            facts = match["job_facts"]
            assert facts["experience_years"] is None or facts["experience_years"] <= 1
            assert facts["education"] in (None, "high school diploma") or not facts[
                "education_strict"]

    def test_upload_reports_what_the_resume_shows(self, client):
        body = _recommend(client).json()
        assert body["resume_education"] in {"associate", "bachelor"}
        assert body["resume_years"] is not None
        assert "job_facts" in body["matches"][0]

    def test_profile_job_types(self, client):
        profile = _recommend(client).json()["profile"]
        body = client.post("/recommendations/profile", json={
            "profile": profile, "max_results": 50, "job_types": ["part_time"],
            "stated_only": True}).json()

        assert body["matches"]
        assert all("part_time" in m["job_facts"]["job_types"] for m in body["matches"])

    def test_no_filters_hide_nothing(self, client):
        assert _recommend(client).json()["hidden_by_filters"] == 0

    @pytest.mark.parametrize("data", [
        {"education": "phd"}, {"experience_years": "-1"}, {"experience_years": "61"},
        {"job_types": "weekend"}, {"job_types": "full_time,"},
    ])
    def test_upload_rejects_bad_filters(self, client, data):
        assert _recommend(client, data).status_code == 422

    def test_profile_rejects_bad_job_type(self, client):
        profile = _recommend(client).json()["profile"]
        response = client.post("/recommendations/profile",
                               json={"profile": profile, "job_types": ["weekend"]})
        assert response.status_code == 422


class TestProfileRecommendations:
    def test_ranks_an_edited_profile(self, client):
        profile = _recommend(client).json()["profile"]
        profile["skills"] = ["CDL", "Hazmat", "Forklift"]
        profile["experience"] = [{"title": "Truck Driver", "company": "Example Freight"}]
        profile["certifications"] = ["Class A CDL"]
        response = client.post("/recommendations/profile",
                               json={"profile": profile, "max_results": 3})
        assert response.status_code == 200
        body = response.json()
        assert body["matches"][0]["job"]["id"] == "fixture:MS-CDL-008"
        assert len(body["matches"]) == 3
        assert body["profile"] is None
        assert body["occupations"][0]["code"] in {"53-3032.00", "53-3033.00"}

    def test_profile_required(self, client):
        assert client.post("/recommendations/profile", json={}).status_code == 422

    @pytest.mark.parametrize("profile", [
        {"experience": [{"title": "Nurse", "years": -1}]},
        {"skills": ["Python"] * 501},
        {"skills": ["x" * 301]},
    ])
    def test_out_of_range_profile_is_rejected(self, client, profile):
        response = client.post("/recommendations/profile", json={"profile": profile})
        assert response.status_code == 422

    def test_any_parsed_profile_can_be_sent_back(self, client):
        jobs = "".join(f"Cashier {n}\nExample Store {n}\nJan 2019 - Feb 2020\n"
                       for n in range(150))
        text = "Jordan Example\n" + "Summary " * 200 + "\nEXPERIENCE\n" + jobs
        parsed = client.post("/resumes/parse", files={"file": ("r.txt", text.encode())}).json()
        response = client.post("/recommendations/profile", json={"profile": parsed["profile"]})
        assert response.status_code == 200

    def test_trimmed_profile_passes_the_limits(self):
        from jobconnect.api.schemas import (
            CandidateProfile,
            Experience,
            check_profile_size,
            trim_to_limits,
        )

        profile = CandidateProfile(
            skills=[f"Skill {n}" for n in range(600)], location="x" * 400,
            experience=[Experience(title="t" * 400, years=200)] * 150)
        trimmed = trim_to_limits(profile)
        assert check_profile_size(trimmed) is trimmed
        assert trimmed.experience[0].years is None

    def test_empty_profile_warns(self, client):
        body = client.post("/recommendations/profile", json={"profile": {}}).json()
        assert any("no titles, skills" in w for w in body["warnings"])


class TestJobs:
    def test_get_job_with_colon_in_id(self, client):
        response = client.get("/jobs/fixture:MS-RN-006")
        assert response.status_code == 200
        assert response.json()["title"].startswith("Registered Nurse")

    def test_closed_job_returned_with_status(self, client):
        assert client.get("/jobs/fixture:MS-DE-036").json()["status"] == "inactive"

    def test_unknown_job(self, client):
        response = client.get("/jobs/fixture:NOPE")
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "job_not_found"


class TestStatus:
    def test_ready(self, client):
        body = client.get("/status").json()
        assert (body["jobs_active"], body["jobs_total"]) == (35, 36)
        assert body["jobs_without_vectors"] == 0
        assert body["data_as_of"] is not None
        assert body["occupation_catalog_loaded"] is True
        assert body["warnings"] == []

    def test_missing_vectors_reported(self, tmp_path, use_services):
        body = use_services(_services(tmp_path, with_vectors=False)).get("/status").json()
        assert body["jobs_without_vectors"] == 35
        assert any("sync_jobs" in w for w in body["warnings"])

    def test_empty_database(self, tmp_path, use_services):
        repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'empty.db'}")
        services = Services(repository, JobRecommender(repository, HashingEmbedder(), False))
        body = use_services(services).get("/status").json()
        assert body["jobs_active"] == 0 and body["data_as_of"] is None
        assert any("No active jobs" in w for w in body["warnings"])


class TestStartup:
    def test_missing_model_and_catalog_do_not_stop_startup(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "embedding_provider", "local")
        monkeypatch.setattr(settings, "embedding_model", "example-org/model-that-does-not-exist")

        def no_catalog():
            raise CatalogNotFoundError("not downloaded")

        monkeypatch.setattr(services_module, "get_matcher", no_catalog)
        services = build_services(f"sqlite:///{tmp_path / 'jobs.db'}")
        assert services.matcher is None
        assert services.recommender.refresh_missing is False
        assert any("embedding model (example-org/model-that-does-not-exist) is not available"
                   in w for w in services.startup_warnings)
        assert any("O*NET catalog" in w for w in services.startup_warnings)

    def test_lifespan_builds_services_once(self, tmp_path, monkeypatch):
        built = []

        def fake_build():
            built.append(1)
            return _services(tmp_path)

        monkeypatch.setattr(app_module, "build_services", fake_build)
        try:
            with TestClient(app) as client:
                assert client.get("/status").json()["jobs_active"] == 35
                client.get("/status")
            assert built == [1]
        finally:
            app.state.services = None


class TestSampleResponse:
    def test_documented_sample_matches_the_schema(self):
        sample = RecommendationResponse.model_validate_json(SAMPLE_RESPONSE.read_text())
        assert len(sample.matches) == 5
        assert all(m.job.is_synthetic for m in sample.matches)


def test_services_built_on_first_request_without_startup(tmp_path, monkeypatch):
    built = []

    def fake_build():
        built.append(1)
        return _services(tmp_path)

    monkeypatch.setattr(services_module, "build_services", fake_build)
    app.state.services = None
    try:
        client = TestClient(app)  # no "with": startup does not run
        assert client.get("/status").json()["jobs_active"] == 35
        client.get("/jobs/fixture:MS-RN-006")
        assert built == [1]
    finally:
        app.state.services = None


def test_bedrock_without_region_does_not_stop_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "bedrock")
    monkeypatch.setattr(settings, "bedrock_region", None)
    monkeypatch.setattr(settings, "aws_region", None)
    services = build_services(f"sqlite:///{tmp_path / 'jobs.db'}")
    assert any("is not available" in w for w in services.startup_warnings)
