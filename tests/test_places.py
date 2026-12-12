"""Tests for the Mississippi place table and the "within N miles" job filter."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobconnect.api.app import app
from jobconnect.api.schemas import CandidateProfile, Experience
from jobconnect.api.services import Services, get_services
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.places import (
    Place,
    PlaceIndex,
    default_places,
    distance_miles,
    normalize_place,
    zip_code,
)
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import HashingEmbedder
from jobconnect.matching.rank import JobRecommender

ROOT = Path(__file__).parent.parent
NURSE = (ROOT / "data" / "fixtures" / "sample_resume_nurse.txt").read_text()


class TestPlaceTable:
    def test_every_fixture_job_city_is_on_the_map(self):
        places = default_places()
        jobs = json.loads((ROOT / "data" / "fixtures" / "sample_jobs.json").read_text())
        jobs = jobs if isinstance(jobs, list) else jobs["jobs"]
        missing = {j["location"] for j in jobs if places.find(j["location"]) is None}
        assert not missing

    @pytest.mark.parametrize("text", ["Jackson", "jackson, ms", "Jackson MS",
                                      "Jackson, Mississippi", " JACKSON "])
    def test_city_spellings(self, text):
        assert default_places().find(text).name == "Jackson"

    def test_punctuation_and_saint(self):
        places = default_places()
        assert places.find("diberville").name == "D'Iberville"
        assert places.find("Saint Martin").name == "St. Martin"

    def test_zip_codes(self):
        places = default_places()
        assert places.find("39759") is not None
        assert places.find("39759-1234") is not None
        assert places.find("38103") is None  # Memphis, Tennessee
        assert zip_code("3975") is None

    def test_unknown_places(self):
        places = default_places()
        assert places.find("Memphis, TN") is None
        assert places.find("") is None
        assert places.find(None) is None

    def test_distance(self):
        places = default_places()
        jackson, brandon = places.find("Jackson"), places.find("Brandon")
        hattiesburg = places.find("Hattiesburg")
        assert 10 < distance_miles(jackson, brandon) < 16
        assert 80 < distance_miles(jackson, hattiesburg) < 95
        assert distance_miles(jackson, jackson) == 0

    def test_normalize(self):
        assert normalize_place("St. Martin, MS") == "saint martin"
        assert normalize_place("Olive-Branch") == "olive branch"

    def test_small_index(self):
        index = PlaceIndex({"here": Place("Here", 32.0, -90.0)}, {})
        assert index.find("Here, MS").name == "Here"
        assert len(index) == 1


@pytest.fixture
def recommender(tmp_path):
    repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")
    ingest(FixtureJobSource(), repository)
    return JobRecommender(repository, HashingEmbedder(), refresh_missing=True)


def _profile():
    return CandidateProfile(skills=["Patient care", "Customer service", "Microsoft Excel"],
                            experience=[Experience(title="Registered Nurse", years=3)])


class TestRadiusFilter:
    def test_no_radius_keeps_name_match(self, recommender):
        result = recommender.recommend(_profile(), top_k=50, location="Jackson",
                                       include_remote=False)
        assert {m.job.location for m in result.matches} == {"Jackson, MS"}
        assert all(m.distance_miles is None for m in result.matches)

    def test_radius_adds_nearby_towns(self, recommender):
        result = recommender.recommend(_profile(), top_k=50, location="Jackson",
                                       include_remote=False, radius_miles=25)
        found = {m.job.location for m in result.matches}
        assert {"Jackson, MS", "Brandon, MS", "Canton, MS"} <= found
        assert "Hattiesburg, MS" not in found
        assert all(m.distance_miles is not None and m.distance_miles <= 25
                   for m in result.matches)

    def test_remote_jobs_follow_include_remote(self, recommender):
        with_remote = recommender.recommend(_profile(), top_k=50, location="Jackson",
                                            radius_miles=25)
        remote = [m for m in with_remote.matches if m.job.remote_type == "remote"]
        assert remote and all(m.distance_miles is None for m in remote)
        without = recommender.recommend(_profile(), top_k=50, location="Jackson",
                                        include_remote=False, radius_miles=25)
        assert not [m for m in without.matches if m.job.remote_type == "remote"]

    def test_zip_without_radius_uses_default(self, recommender):
        jackson_zip = "39201"
        result = recommender.recommend(_profile(), top_k=50, location=jackson_zip,
                                       include_remote=False)
        assert result.matches
        assert all(m.distance_miles <= 25 for m in result.matches)

    def test_unknown_place_falls_back_to_name_match(self, recommender):
        result = recommender.recommend(_profile(), top_k=50, location="Atlantis",
                                       include_remote=False, radius_miles=25)
        assert not result.matches
        assert any("could not find" in w for w in result.warnings)

    def test_remote_only_ignores_radius(self, recommender):
        result = recommender.recommend(_profile(), top_k=50, location="Jackson",
                                       remote_only=True, radius_miles=10)
        assert result.matches
        assert all(m.job.remote_type == "remote" for m in result.matches)


class TestRadiusApi:
    @pytest.fixture
    def client(self, tmp_path):
        repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")
        ingest(FixtureJobSource(), repository)
        recommender = JobRecommender(repository, HashingEmbedder(), refresh_missing=True)
        services = Services(repository=repository, recommender=recommender, matcher=None)
        app.dependency_overrides[get_services] = lambda: services
        yield TestClient(app)
        app.dependency_overrides.clear()

    def test_upload_with_radius(self, client):
        response = client.post(
            "/recommendations",
            files={"file": ("resume.txt", NURSE.encode(), "text/plain")},
            data={"location": "Jackson", "radius_miles": "25", "max_results": "20",
                  "include_remote": "false"},
        )
        assert response.status_code == 200
        miles = [m["distance_miles"] for m in response.json()["matches"]]
        assert miles and all(d is not None and d <= 25 for d in miles)

    def test_profile_endpoint_radius_limits(self, client):
        body = {"profile": {"skills": ["Patient care"]}, "location": "Jackson"}
        assert client.post("/recommendations/profile",
                           json={**body, "radius_miles": 50}).status_code == 200
        assert client.post("/recommendations/profile",
                           json={**body, "radius_miles": 0}).status_code == 422
        assert client.post("/recommendations/profile",
                           json={**body, "radius_miles": 500}).status_code == 422
