"""
Tests for Google sign-in, stored resumes, and the /me endpoints.

Google is never called: a fake verifier returns a fictional identity. Files go to a
temporary folder and the database is a temporary SQLite file.
"""

import logging
from datetime import timedelta
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient

import jobconnect.accounts.resumes as resumes_module
from jobconnect.accounts.auth import (
    AuthError,
    GoogleIdentity,
    identity_from_claims,
    issue_token,
    read_token,
)
from jobconnect.accounts.file_store import LocalFileStore, S3FileStore, get_file_store, new_key
from jobconnect.accounts.models import UserRow
from jobconnect.accounts.repository import AccountRepository
from jobconnect.accounts.resumes import RULE_BASED_KEY, display_filename
from jobconnect.api.app import app
from jobconnect.api.schemas import CandidateProfile
from jobconnect.api.services import Services, get_services
from jobconnect.config import settings
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import HashingEmbedder, refresh_job_embeddings
from jobconnect.matching.rank import JobRecommender

FIXTURES = Path(__file__).parent.parent / "data" / "fixtures"
NURSE = (FIXTURES / "sample_resume_nurse.txt").read_bytes()
DRIVER = (FIXTURES / "sample_resume_truck_driver.txt").read_bytes()
SECRET = "test-secret-" + "x" * 40
TEST_USER = GoogleIdentity(sub="1001", email="test.user@example.com", name="Test User")


def fake_verifier(token: str) -> GoogleIdentity:
    if token == "good-google-token":
        return TEST_USER
    raise AuthError("rejected")


@pytest.fixture
def services(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "accounts_enabled", True)
    monkeypatch.setattr(settings, "session_secret", SECRET)
    repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jc.db'}")
    ingest(FixtureJobSource(), repository)
    embedder = HashingEmbedder()
    refresh_job_embeddings(repository, embedder)
    return Services(
        repository=repository,
        recommender=JobRecommender(repository, embedder, refresh_missing=False),
        accounts=AccountRepository(repository.engine),
        file_store=LocalFileStore(tmp_path / "resumes"),
        google_verifier=fake_verifier,
    )


@pytest.fixture
def client(services):
    app.dependency_overrides[get_services] = lambda: services
    yield TestClient(app)
    app.dependency_overrides.clear()


def _sign_in(client) -> dict:
    response = client.post("/auth/google", json={"credential": "good-google-token"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _upload(client, headers, content=NURSE, name="nurse_resume.txt"):
    return client.put("/me/resume", headers=headers, files={"file": (name, content)})


@pytest.fixture
def parse_counter(monkeypatch):
    calls = []
    real = resumes_module.parse_extracted

    def counting(upload):
        calls.append(1)
        return real(upload)

    monkeypatch.setattr(resumes_module, "parse_extracted", counting)
    return calls


class TestSignIn:
    def test_accounts_off_by_default(self, services, monkeypatch):
        monkeypatch.setattr(settings, "accounts_enabled", False)
        app.dependency_overrides[get_services] = lambda: services
        try:
            response = TestClient(app).get("/me")
        finally:
            app.dependency_overrides.clear()
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "accounts_disabled"

    def test_sign_in_returns_token_and_user(self, client):
        body = client.post("/auth/google", json={"credential": "good-google-token"}).json()
        assert body["token_type"] == "bearer"
        assert body["user"]["email"] == "test.user@example.com"
        assert read_token(body["access_token"], SECRET) == body["user"]["id"]

    def test_signing_in_again_is_the_same_user(self, client):
        first = client.post("/auth/google", json={"credential": "good-google-token"}).json()
        second = client.post("/auth/google", json={"credential": "good-google-token"}).json()
        assert first["user"]["id"] == second["user"]["id"]

    def test_missing_session_secret_creates_no_account(self, client, services, monkeypatch):
        monkeypatch.setattr(settings, "session_secret", None)
        response = client.post("/auth/google", json={"credential": "good-google-token"})
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "sign_in_unavailable"
        assert services.accounts.digest_users() == []
        with services.repository.session() as session:
            assert session.query(UserRow).count() == 0

    def test_bad_google_token(self, client):
        response = client.post("/auth/google", json={"credential": "forged-google-token"})
        assert response.status_code == 401
        assert response.json()["detail"]["code"] == "google_sign_in_failed"

    def test_google_unreachable(self, client, services):
        from jobconnect.accounts.auth import GoogleUnavailableError

        def unreachable(token):
            raise GoogleUnavailableError("down")

        services.google_verifier = unreachable
        response = client.post("/auth/google", json={"credential": "good-google-token"})
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "google_unavailable"

    def test_me_needs_a_token(self, client):
        response = client.get("/me")
        assert response.status_code == 401
        assert response.json()["detail"]["code"] == "not_signed_in"

    def test_invalid_and_expired_tokens(self, client):
        for token in ("not-a-token", issue_token("someone", SECRET, days=-1)[0],
                      issue_token("someone", "other-secret-" + "y" * 40)[0]):
            response = client.get("/me", headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 401
            assert response.json()["detail"]["code"] == "session_expired"

    def test_me_without_resume(self, client):
        body = client.get("/me", headers=_sign_in(client)).json()
        assert body["user"]["name"] == "Test User"
        assert body["resume"] is None
        assert body["preferences"]["digest_opt_in"] is False

    def test_logs_have_no_email_or_name(self, client, caplog):
        with caplog.at_level(logging.INFO):
            _upload(client, _sign_in(client))
        assert "test.user@example.com" not in caplog.text
        assert "Test User" not in caplog.text
        assert "nurse_resume" not in caplog.text


class TestStoredResume:
    def test_upload_stores_file_and_profile(self, client, services, parse_counter):
        headers = _sign_in(client)
        body = _upload(client, headers).json()
        assert body["reused"] is False
        assert body["resume"]["filename"] == "nurse_resume.txt"
        assert "BLS" in body["resume"]["profile"]["skills"]
        assert body["resume"]["read_by_ai"] is False
        assert len(parse_counter) == 1
        assert list((services.file_store.root).rglob("*.txt"))

    def test_same_file_again_is_not_read_again(self, client, parse_counter):
        headers = _sign_in(client)
        _upload(client, headers)
        body = _upload(client, headers, name="renamed.txt").json()
        assert body["reused"] is True
        assert len(parse_counter) == 1

    def test_new_file_replaces_old_file(self, client, services):
        headers = _sign_in(client)
        _upload(client, headers)
        _upload(client, headers, content=DRIVER, name="driver.txt")
        files = list(services.file_store.root.rglob("*.txt"))
        assert len(files) == 1
        assert files[0].read_bytes() == DRIVER

    def test_fallback_profile_is_read_again_by_ai(self, client, services, parse_counter,
                                                  monkeypatch):
        headers = _sign_in(client)
        _upload(client, headers)  # rule-based reader, as if the AI reader had fallen back
        monkeypatch.setattr(resumes_module, "current_parser_key",
                            lambda: "BedrockLLMParser:model:v")
        assert services.accounts.get_resume(
            services.accounts.sign_in("1001", "x@example.com", None).id
        ).parsed_by == RULE_BASED_KEY
        body = _upload(client, headers).json()
        assert body["reused"] is False
        assert len(parse_counter) == 2

    def test_corrections_kept_when_same_file_uploaded(self, client, parse_counter,
                                                      monkeypatch):
        headers = _sign_in(client)
        profile = _upload(client, headers).json()["resume"]["profile"]
        profile["skills"] = profile["skills"] + ["IV therapy"]
        saved = client.put("/me/profile", headers=headers, json=profile).json()
        assert saved["edited"] is True
        monkeypatch.setattr(resumes_module, "current_parser_key",
                            lambda: "BedrockLLMParser:model:v")
        body = _upload(client, headers).json()
        assert body["reused"] is True
        assert "IV therapy" in body["resume"]["profile"]["skills"]
        assert len(parse_counter) == 1

    def test_same_scan_again_is_not_read_again(self, client, monkeypatch):
        from jobconnect.api import routes
        from tests.test_scan_reader import RESUME, FakeReader, ScanText, _scanned_pdf

        reader = FakeReader(ScanText(RESUME, []))
        monkeypatch.setattr(routes, "scan_reader", lambda: reader)
        headers = _sign_in(client)
        scan = _scanned_pdf()
        assert _upload(client, headers, scan, "scan.pdf").json()["reused"] is False
        assert _upload(client, headers, scan, "scan.pdf").json()["reused"] is True
        assert reader.reads == 1

    def test_download_returns_original_file(self, client):
        headers = _sign_in(client)
        _upload(client, headers)
        response = client.get("/me/resume/file", headers=headers)
        assert response.status_code == 200
        assert response.content == NURSE
        assert 'filename="nurse_resume.txt"' in response.headers["content-disposition"]

    def test_download_with_non_latin_filename(self, client):
        headers = _sign_in(client)
        _upload(client, headers, name="履歴書 résumé.txt")
        response = client.get("/me/resume/file", headers=headers)
        assert response.status_code == 200
        disposition = response.headers["content-disposition"]
        assert 'filename=" rsum.txt"' not in disposition
        assert "filename*=UTF-8''" in disposition
        assert "%E5%B1%A5" in disposition  # the UTF-8 name, percent-encoded

    def test_ascii_fallback_name(self):
        from jobconnect.api.account_routes import content_disposition

        assert content_disposition("履歴書.pdf", "pdf").startswith(
            'attachment; filename="resume.pdf"')
        assert content_disposition("cv.docx", "docx").startswith('attachment; filename="cv.docx"')

    def test_profile_and_download_need_a_resume(self, client):
        headers = _sign_in(client)
        assert client.get("/me/resume/file", headers=headers).status_code == 404
        response = client.put("/me/profile", headers=headers, json={"skills": ["CDL"]})
        assert response.json()["detail"]["code"] == "no_resume"
        assert client.get("/me/recommendations", headers=headers).status_code == 404

    def test_upload_errors_use_the_usual_codes(self, client):
        response = _upload(client, _sign_in(client), content=b"", name="empty.txt")
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "empty_file"

    def test_recommendations_from_stored_profile(self, client, parse_counter):
        headers = _sign_in(client)
        _upload(client, headers)
        client.put("/me/preferences", headers=headers,
                   json={"digest_opt_in": True, "digest_location": "Hattiesburg"})
        body = client.get("/me/recommendations", headers=headers).json()
        assert body["matches"][0]["job"]["id"] == "fixture:MS-RN-006"
        assert all("Hattiesburg" in m["job"]["location"] or m["job"]["remote_type"] == "remote"
                   for m in body["matches"])
        assert len(parse_counter) == 1

    def test_recommendations_with_search_words_and_explicit_filters(self, client):
        headers = _sign_in(client)
        _upload(client, headers)
        client.put("/me/preferences", headers=headers,
                   json={"digest_opt_in": True, "digest_location": "Hattiesburg"})
        # An empty location means anywhere, not the saved email city
        body = client.get("/me/recommendations", headers=headers, params={
            "q": "nurse", "location": "", "include_remote": "true", "remote_only": "false",
            "max_results": 50}).json()

        assert body["matches"]
        assert all("nurse" in (m["job"]["title"] + m["job"]["description"]
                               + (m["job"]["requirements"] or "")).lower()
                   for m in body["matches"])
        assert any("Hattiesburg" not in (m["job"]["location"] or "") for m in body["matches"])

    def test_recommendations_with_job_filters(self, client):
        headers = _sign_in(client)
        _upload(client, headers)
        body = client.get("/me/recommendations", headers=headers, params={
            "location": "", "experience_years": 1, "max_results": 50}).json()

        assert body["hidden_by_filters"] > 0
        assert all((m["job_facts"]["experience_years"] or 0) <= 1 for m in body["matches"])

    def test_delete_resume(self, client, services):
        headers = _sign_in(client)
        _upload(client, headers)
        assert client.delete("/me/resume", headers=headers).status_code == 204
        assert client.get("/me", headers=headers).json()["resume"] is None
        assert not list(services.file_store.root.rglob("*.txt"))

    def test_delete_account_removes_everything(self, client, services):
        headers = _sign_in(client)
        _upload(client, headers)
        assert client.delete("/me", headers=headers).status_code == 204
        assert not list(services.file_store.root.rglob("*.txt"))
        assert client.get("/me", headers=headers).status_code == 401


    def test_delete_account_removes_left_over_files(self, client, services):
        headers = _sign_in(client)
        _upload(client, headers)
        user_id = client.get("/me", headers=headers).json()["user"]["id"]
        services.file_store.put(new_key(user_id, "pdf"), b"%PDF orphan")
        assert client.delete("/me", headers=headers).status_code == 204
        assert not list(services.file_store.root.rglob("*.*"))

    def test_failed_file_delete_keeps_the_account(self, client, services, monkeypatch):
        headers = _sign_in(client)
        _upload(client, headers)

        def broken(user_id):
            raise OSError("storage unavailable")

        monkeypatch.setattr(services.file_store, "delete_user_files", broken)
        failing = TestClient(app, raise_server_exceptions=False)
        assert failing.delete("/me", headers=headers).status_code == 500
        assert client.get("/me", headers=headers).json()["resume"] is not None

    def test_upload_after_account_deleted_is_not_saved(self, services):
        user = services.accounts.sign_in("2002", "x@example.com", None)
        services.accounts.delete_user(user.id)
        with pytest.raises(LookupError):
            services.accounts.save_resume(
                user.id, file_key=new_key(user.id, "txt"), file_sha256="0", file_type="txt",
                file_size=1, filename="r.txt", parsed_by="x", profile=CandidateProfile())
        assert services.accounts.get_resume(user.id) is None

    def test_missing_stored_file_is_404(self, client, services):
        headers = _sign_in(client)
        _upload(client, headers)
        for path in services.file_store.root.rglob("*.txt"):
            path.unlink()
        response = client.get("/me/resume/file", headers=headers)
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "resume_file_missing"


class TestPreferencesAndUnsubscribe:
    def test_update_preferences(self, client):
        headers = _sign_in(client)
        body = client.put("/me/preferences", headers=headers,
                          json={"digest_opt_in": True, "digest_location": "  Jackson ",
                                "digest_remote_only": True}).json()
        assert body == {"digest_opt_in": True, "digest_location": "Jackson",
                        "digest_include_remote": True, "digest_remote_only": True}

    def test_unsubscribe_link(self, client, services):
        headers = _sign_in(client)
        client.put("/me/preferences", headers=headers, json={"digest_opt_in": True})
        user = services.accounts.sign_in("1001", "test.user@example.com", "Test User")
        # Opening the link (or a mail scanner following it) only shows a confirm button
        page = client.get(f"/unsubscribe?token={user.unsubscribe_token}")
        assert page.status_code == 200 and "<form method='post'" in page.text
        assert client.get("/me", headers=headers).json()["preferences"]["digest_opt_in"] is True
        response = client.post(f"/unsubscribe?token={user.unsubscribe_token}")
        assert response.status_code == 200
        assert "no longer get weekly job emails" in response.text
        assert client.get("/me", headers=headers).json()["preferences"]["digest_opt_in"] is False

    def test_unknown_unsubscribe_token(self, client):
        assert client.post("/unsubscribe?token=nonexistent-token").status_code == 404


class TestAuthHelpers:
    CLAIMS = {"iss": "https://accounts.google.com", "sub": "1001", "email": "a@example.com",
              "email_verified": True, "name": "A"}

    def test_valid_claims(self):
        assert identity_from_claims(self.CLAIMS).sub == "1001"

    @pytest.mark.parametrize("change", [{"iss": "evil.example.com"}, {"email_verified": False},
                                        {"email": ""}, {"sub": ""}])
    def test_rejected_claims(self, change):
        with pytest.raises(AuthError):
            identity_from_claims({**self.CLAIMS, **change})

    def test_short_secret_rejected(self):
        with pytest.raises(AuthError):
            issue_token("u1", secret="short")

    def test_token_without_expiry_rejected(self):
        token = jwt.encode({"sub": "u1", "iss": "jobconnect"}, SECRET, algorithm="HS256")
        with pytest.raises(AuthError):
            read_token(token, SECRET)

    def test_token_lifetime(self):
        token, expires = issue_token("u1", SECRET, days=7)
        claims = jwt.decode(token, SECRET, algorithms=["HS256"], issuer="jobconnect")
        assert claims["exp"] == int(expires.timestamp())
        assert timedelta(days=6) < expires - expires.now(expires.tzinfo) <= timedelta(days=7)

    def test_missing_client_id(self, monkeypatch):
        from jobconnect.accounts.auth import verify_google_token

        monkeypatch.setattr(settings, "google_client_id", None)
        with pytest.raises(AuthError):
            verify_google_token("header.payload.signature")

    def test_google_errors_are_mapped(self, monkeypatch):
        from google.auth import exceptions as google_exceptions
        from google.oauth2 import id_token

        from jobconnect.accounts.auth import GoogleUnavailableError, verify_google_token

        for error, expected in ((google_exceptions.TransportError("no network"),
                                 GoogleUnavailableError),
                                (google_exceptions.GoogleAuthError("bad issuer"), AuthError)):
            def fail(*args, error=error, **kwargs):
                raise error

            monkeypatch.setattr(id_token, "verify_oauth2_token", fail)
            with pytest.raises(expected):
                verify_google_token("header.payload.signature",
                                    client_id="client.apps.googleusercontent.com")

    def test_google_rejection_becomes_auth_error(self, monkeypatch):
        from google.oauth2 import id_token

        from jobconnect.accounts.auth import verify_google_token

        def reject(*args, **kwargs):
            raise ValueError("Token expired")

        monkeypatch.setattr(id_token, "verify_oauth2_token", reject)
        with pytest.raises(AuthError):
            verify_google_token("header.payload.signature",
                                client_id="client.apps.googleusercontent.com")


    def test_garbage_token_is_rejected_without_asking_google(self, monkeypatch):
        from google.oauth2 import id_token

        from jobconnect.accounts.auth import verify_google_token

        monkeypatch.setattr(id_token, "verify_oauth2_token",
                            lambda *a, **k: pytest.fail("Google was called"))
        with pytest.raises(AuthError):
            verify_google_token("not-a-token", client_id="client.apps.googleusercontent.com")

    def test_google_keys_are_fetched_once(self, monkeypatch):
        from google.auth.transport import requests as google_requests

        from jobconnect.accounts import auth

        fetches = []

        class Response:
            status, headers, data = 200, {}, b"{}"

        class FakeRequest:
            def __call__(self, url, method="GET", **kwargs):
                fetches.append(url)
                return Response()

        monkeypatch.setattr(google_requests, "Request", FakeRequest)
        monkeypatch.setattr(auth, "_certs_cache", {})
        request = auth._google_request(google_requests)
        request("https://www.googleapis.com/oauth2/v1/certs")
        auth._google_request(google_requests)("https://www.googleapis.com/oauth2/v1/certs")
        assert len(fetches) == 1


class TestFileStores:
    def test_keys_cannot_leave_the_folder(self, tmp_path):
        store = LocalFileStore(tmp_path)
        for key in ("../etc/passwd", "u1/../../x.txt", "u1/x.exe", "/abs/x.txt"):
            with pytest.raises(ValueError):
                store.put(key, b"x")

    def test_local_round_trip(self, tmp_path):
        store = LocalFileStore(tmp_path)
        key = new_key("user-1", "pdf")
        store.put(key, b"%PDF-1.4")
        assert store.get(key) == b"%PDF-1.4"
        assert (tmp_path / key).stat().st_mode & 0o777 == 0o600
        store.delete(key)
        store.delete(key)  # deleting twice is fine
        assert not (tmp_path / key).exists()

    def test_s3_store_encrypts(self):
        class FakeS3:
            def __init__(self):
                self.objects, self.put_args = {}, None
                self.refuse_deletes = False

            def put_object(self, **kwargs):
                self.put_args = kwargs
                self.objects[kwargs["Key"]] = kwargs["Body"]

            def get_object(self, **kwargs):
                import io
                return {"Body": io.BytesIO(self.objects[kwargs["Key"]])}

            def delete_object(self, **kwargs):
                self.objects.pop(kwargs["Key"], None)

            def get_paginator(self, name):
                objects = self.objects

                class Paginator:
                    def paginate(self, Bucket, Prefix):  # noqa: N803 (boto3 names)
                        keys = [k for k in objects if k.startswith(Prefix)]
                        yield {"Contents": [{"Key": k} for k in keys]}

                return Paginator()

            def delete_objects(self, Bucket, Delete):  # noqa: N803 (boto3 names)
                if self.refuse_deletes:
                    return {"Errors": [{"Key": Delete["Objects"][0]["Key"]}]}
                for item in Delete["Objects"]:
                    self.objects.pop(item["Key"])
                return {}

        fake = FakeS3()
        store = S3FileStore("bucket", client=fake)
        key = new_key("user-1", "docx")
        store.put(key, b"PK")
        assert fake.put_args["ServerSideEncryption"] == "aws:kms"
        assert fake.put_args["Key"] == "resumes/" + key
        assert store.get(key) == b"PK"
        store.delete(key)
        assert not fake.objects
        store.put(new_key("user-1", "pdf"), b"%PDF")
        store.put(new_key("user-10", "pdf"), b"%PDF")
        store.delete_user_files("user-1")
        assert [k.split("/")[1] for k in fake.objects] == ["user-10"]
        fake.refuse_deletes = True
        with pytest.raises(OSError):
            store.delete_user_files("user-10")

    def test_store_choice(self, monkeypatch):
        assert isinstance(get_file_store("local"), LocalFileStore)
        monkeypatch.setattr(settings, "resume_s3_bucket", None)
        with pytest.raises(ValueError):
            get_file_store("s3")
        with pytest.raises(ValueError):
            get_file_store("ftp")


class TestStartup:
    def test_accounts_off_builds_nothing(self, tmp_path, monkeypatch):
        from jobconnect.api.services import build_accounts

        monkeypatch.setattr(settings, "accounts_enabled", False)
        repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'a.db'}")
        assert build_accounts(repository, []) == (None, None, None)

    def test_missing_settings_warn(self, tmp_path, monkeypatch):
        from jobconnect.api.services import build_accounts

        monkeypatch.setattr(settings, "accounts_enabled", True)
        monkeypatch.setattr(settings, "google_client_id", None)
        monkeypatch.setattr(settings, "session_secret", None)
        monkeypatch.setattr(settings, "resume_storage", "local")
        monkeypatch.setattr(settings, "resume_storage_dir", str(tmp_path / "files"))
        warnings = []
        repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'a.db'}")
        accounts, store, verifier = build_accounts(repository, warnings)
        assert isinstance(accounts, AccountRepository) and isinstance(store, LocalFileStore)
        assert "GOOGLE_CLIENT_ID and SESSION_SECRET" in warnings[0]


class TestFilenames:
    @pytest.mark.parametrize("name, expected", [
        ("resume.pdf", "resume.pdf"), ("C:/Users/a/my cv.docx", "my cv.docx"),
        ('evil".pdf', "evil.pdf"), ("", "resume"), ("../../x.txt", "x.txt"),
    ])
    def test_display_filename(self, name, expected):
        assert display_filename(name) == expected
