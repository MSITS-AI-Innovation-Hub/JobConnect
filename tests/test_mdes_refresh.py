"""
Tests for the daily MDES refresh (scripts/refresh_mdes.py), the S3 copy of the collected
file (jobconnect.jobs.sources.mdes_s3), and sync_jobs loading that copy.

Nothing touches the network or AWS: S3 is a fake client, the MDES site is the FakeWings
fake from test_mdes_wings, and the database and store file live in tmp_path.
"""

import importlib.util
import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from jobconnect.config import settings
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import ACTIVE
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources import mdes_s3, mdes_wings
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.jobs.sources.mdes_wings import CollectionStore
from jobconnect.matching.embeddings import HashingEmbedder

from .test_mdes_wings import FakeWings, stored

URI = "s3://example-test-bucket/job-data/mdes/collected.jsonl"
BUCKET, KEY = "example-test-bucket", "job-data/mdes/collected.jsonl"


def load_script(name):
    path = settings.project_root / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"script_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


refresh_mdes = load_script("refresh_mdes")
sync_jobs = load_script("sync_jobs")


# -- fakes -----------------------------------------------------------------------------------


class FakeClientError(Exception):
    """Shaped like botocore's ClientError: the code is in response["Error"]["Code"]."""

    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3:
    """Objects in a dict keyed by (bucket, key); records every call."""

    def __init__(self, objects=None, get_error=None):
        self.objects = dict(objects or {})
        self.get_error = get_error
        self.gets = []
        self.puts = []

    def get_object(self, Bucket, Key):  # noqa: N803 (boto3 names)
        self.gets.append((Bucket, Key))
        if self.get_error:
            raise self.get_error
        if (Bucket, Key) not in self.objects:
            raise FakeClientError("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket, Key, Body, ContentType=None):  # noqa: N803 (boto3 names)
        self.puts.append({"Bucket": Bucket, "Key": Key, "ContentType": ContentType})
        self.objects[(Bucket, Key)] = Body


def jsonl(*records) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in records).encode("utf-8")


def today():
    return datetime.now(timezone.utc).date()


def posted(days_ago: int) -> str:
    """M/D/YYYY as on the results page, relative to today so the window always holds."""
    day = today() - timedelta(days=days_ago)
    return f"{day.month}/{day.day}/{day.year}"


def recent_record(job_id: str, days_ago: int = 1) -> dict:
    return stored(job_id=job_id,
                  listed={"posted": (today() - timedelta(days=days_ago)).isoformat(),
                          "city": "Forest", "state": "MS"},
                  detail={"title": f"Synthetic Job {job_id}", "company": "Example Employer",
                          "description": "Synthetic duties."})


# -- isolation -------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Store file, database and S3 setting point at tmp_path; real AWS is never reached."""
    monkeypatch.setattr(settings, "mdes_store_path", str(tmp_path / "mdes" / "collected.jsonl"))
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'jobs.db'}")
    monkeypatch.setattr(settings, "mdes_store_s3_uri", None)

    def no_aws():
        raise AssertionError("a test reached the real S3 client")

    monkeypatch.setattr(mdes_s3, "make_client", no_aws)
    monkeypatch.setattr(mdes_wings, "_occupation_code", lambda title: None)


@pytest.fixture
def store_file(tmp_path):
    return tmp_path / "mdes" / "collected.jsonl"


@pytest.fixture
def fake_s3(monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(mdes_s3, "make_client", lambda: s3)
    monkeypatch.setattr(settings, "mdes_store_s3_uri", URI)
    return s3


@pytest.fixture
def site(monkeypatch):
    """The fake MDES site; the refresh's PoliteClient is replaced by its client."""
    wings = FakeWings({"a": [[("900101", posted(0)), ("900102", posted(1))]]}, total=2)
    monkeypatch.setattr(refresh_mdes, "PoliteClient",
                        lambda delay, budget: wings.client(budget=budget))
    return wings


@pytest.fixture
def hashing(monkeypatch):
    monkeypatch.setattr(refresh_mdes, "get_embedder", lambda *a: HashingEmbedder())
    monkeypatch.setattr(sync_jobs, "get_embedder", lambda *a: HashingEmbedder())


@pytest.fixture
def repository():
    """The tmp database with the synthetic sample jobs loaded, as on a fresh deployment."""
    repo = JobRepository.from_url(settings.database_url)
    assert ingest(FixtureJobSource(), repo).succeeded
    assert repo.count("fixture", ACTIVE) > 0
    return repo


# -- parse_s3_uri ----------------------------------------------------------------------------


class TestParseS3Uri:
    def test_bucket_and_key(self):
        assert mdes_s3.parse_s3_uri(URI) == (BUCKET, KEY)

    def test_key_at_bucket_root(self):
        assert mdes_s3.parse_s3_uri("s3://my.bucket-1/file.jsonl") == ("my.bucket-1",
                                                                       "file.jsonl")

    @pytest.mark.parametrize("uri", [
        "", None, "https://example-test-bucket/file.jsonl", "example-test-bucket/file.jsonl",
        "s3://", "s3://example-test-bucket", "s3://example-test-bucket/",
        "s3://example-test-bucket/folder/", "s3://Example_Bucket/file.jsonl",
        "s3://ab/file.jsonl", "s3://example-test-bucket//file.jsonl",
    ])
    def test_invalid(self, uri):
        with pytest.raises(ValueError):
            mdes_s3.parse_s3_uri(uri)


# -- download_store / upload_store -----------------------------------------------------------


class TestDownloadStore:
    def test_writes_object_to_path(self, tmp_path):
        data = jsonl(recent_record("900001"))
        s3 = FakeS3({(BUCKET, KEY): data})
        path = tmp_path / "new" / "folder" / "collected.jsonl"

        assert mdes_s3.download_store(URI, path, client=s3) is True
        assert path.read_bytes() == data
        assert s3.gets == [(BUCKET, KEY)]
        assert [p.name for p in path.parent.iterdir()] == ["collected.jsonl"]  # no temp

    def test_replaces_existing_file(self, tmp_path):
        path = tmp_path / "collected.jsonl"
        path.write_bytes(b"old\n")
        s3 = FakeS3({(BUCKET, KEY): b"new\n"})

        assert mdes_s3.download_store(URI, path, client=s3)
        assert path.read_bytes() == b"new\n"

    @pytest.mark.parametrize("code", ["NoSuchKey", "404"])
    def test_missing_object_returns_false(self, tmp_path, code):
        path = tmp_path / "collected.jsonl"
        path.write_bytes(b"local\n")

        assert mdes_s3.download_store(URI, path, client=FakeS3(
            get_error=FakeClientError(code))) is False
        assert path.read_bytes() == b"local\n"  # left as it was

    def test_other_errors_raise(self, tmp_path):
        s3 = FakeS3(get_error=FakeClientError("AccessDenied"))

        with pytest.raises(FakeClientError):
            mdes_s3.download_store(URI, tmp_path / "collected.jsonl", client=s3)
        assert not (tmp_path / "collected.jsonl").exists()

    def test_uses_default_client(self, tmp_path, fake_s3):
        fake_s3.objects[(BUCKET, KEY)] = b"x\n"

        assert mdes_s3.download_store(URI, tmp_path / "c.jsonl")
        assert fake_s3.gets == [(BUCKET, KEY)]


class TestUploadStore:
    def test_puts_file_bytes(self, tmp_path):
        path = tmp_path / "collected.jsonl"
        path.write_bytes(jsonl(recent_record("900001")))
        s3 = FakeS3()

        mdes_s3.upload_store(path, URI, client=s3)

        assert s3.objects[(BUCKET, KEY)] == path.read_bytes()
        assert s3.puts == [{"Bucket": BUCKET, "Key": KEY,
                            "ContentType": "application/x-ndjson"}]

    def test_invalid_uri_puts_nothing(self, tmp_path):
        path = tmp_path / "collected.jsonl"
        path.write_bytes(b"x\n")
        s3 = FakeS3()

        with pytest.raises(ValueError):
            mdes_s3.upload_store(path, "s3://example-test-bucket/", client=s3)
        assert s3.puts == []


# -- refresh_mdes ----------------------------------------------------------------------------


@pytest.mark.usefixtures("hashing")
class TestRefresh:
    def test_end_to_end(self, repository, fake_s3, site, store_file, capsys):
        fake_s3.objects[(BUCKET, KEY)] = jsonl(recent_record("900001", days_ago=2))

        assert refresh_mdes.main([]) == 0

        # The S3 file was downloaded, topped up with two new jobs, and uploaded back
        assert site.detail_requests() == ["900101", "900102"]
        uploaded = fake_s3.objects[(BUCKET, KEY)].decode("utf-8").splitlines()
        assert sorted(json.loads(line)["job_id"] for line in uploaded) == [
            "900001", "900101", "900102"]
        assert len(fake_s3.puts) == 1
        assert store_file.read_bytes() == fake_s3.objects[(BUCKET, KEY)]
        # Loaded as source mdes; the samples are retired
        assert repository.count("mdes", ACTIVE) == 3
        assert repository.count("fixture", ACTIVE) == 0
        assert repository.count("fixture") > 0
        out = capsys.readouterr().out
        assert "2 new" in out and "retired" in out
        assert "Embeddings (hashing-bow-v1): 3 computed" in out
        assert "Synthetic duties" not in out  # descriptions are never printed

    def test_nothing_new_is_not_uploaded(self, repository, fake_s3, site, capsys):
        fake_s3.objects[(BUCKET, KEY)] = jsonl(recent_record("900101", 0),
                                               recent_record("900102", 1))

        assert refresh_mdes.main(["--no-embeddings"]) == 0

        assert site.detail_requests() == []
        assert fake_s3.puts == []
        assert "S3 not updated" in capsys.readouterr().out
        assert repository.count("mdes", ACTIVE) == 2

    def test_pruned_jobs_are_uploaded(self, repository, fake_s3, site):
        old = recent_record("800001", days_ago=mdes_wings.EXPIRE_AFTER_DAYS + 5)
        fake_s3.objects[(BUCKET, KEY)] = jsonl(old, recent_record("900101", 0),
                                               recent_record("900102", 1))

        assert refresh_mdes.main(["--no-embeddings"]) == 0

        assert len(fake_s3.puts) == 1
        uploaded = fake_s3.objects[(BUCKET, KEY)].decode("utf-8")
        assert "800001" not in uploaded

    def test_stopped_collector_still_uploads(self, repository, fake_s3, site, capsys):
        site.fail_details = {"900102"}

        assert refresh_mdes.main(["--no-embeddings"]) == 0

        out = capsys.readouterr().out
        assert "Collector stopped early" in out and "500" in out
        assert len(fake_s3.puts) == 1
        assert "900101" in fake_s3.objects[(BUCKET, KEY)].decode("utf-8")
        assert repository.count("mdes", ACTIVE) == 1

    def test_unexpected_collector_error_still_uploads(self, repository, fake_s3, site,
                                                      monkeypatch):
        real_parse = mdes_wings.parse_detail

        def parse_detail(page):
            if "Synthetic Job 900102" in page:
                raise ValueError("synthetic unreadable page")
            return real_parse(page)

        monkeypatch.setattr(mdes_wings, "parse_detail", parse_detail)

        with pytest.raises(ValueError):
            refresh_mdes.main(["--no-embeddings"])
        assert len(fake_s3.puts) == 1
        assert "900101" in fake_s3.objects[(BUCKET, KEY)].decode("utf-8")
        assert repository.count("mdes") == 0  # the load did not run

    def test_first_run_starts_empty(self, repository, fake_s3, site, capsys):
        assert refresh_mdes.main(["--no-embeddings"]) == 0

        assert "No file in S3 yet; starting empty" in capsys.readouterr().out
        assert len(fake_s3.puts) == 1
        assert repository.count("mdes", ACTIVE) == 2

    def test_no_collect_loads_s3_file(self, repository, fake_s3, site, capsys):
        fake_s3.objects[(BUCKET, KEY)] = jsonl(recent_record("900001"))

        assert refresh_mdes.main(["--no-collect"]) == 0

        assert site.session.calls == []
        assert fake_s3.puts == []
        assert repository.count("mdes", ACTIVE) == 1
        assert repository.count("fixture", ACTIVE) == 0
        out = capsys.readouterr().out
        assert "--no-collect" in out and "1 computed" in out

    def test_without_s3_uses_local_file(self, repository, site, store_file):
        CollectionStore(store_file).add(recent_record("900001"))

        assert refresh_mdes.main(["--no-embeddings"]) == 0

        assert sorted(CollectionStore(store_file).records) == ["900001", "900101", "900102"]
        assert repository.count("mdes", ACTIVE) == 3

    def test_load_failure_exits_1(self, repository, fake_s3, capsys):
        # No file in S3, none locally, nothing collected: the load has nothing to read
        assert refresh_mdes.main(["--no-collect"]) == 1

        out = capsys.readouterr().out
        assert "Load failed" in out and "No collected MDES jobs" in out
        assert repository.count("mdes") == 0
        assert repository.count("fixture", ACTIVE) > 0  # samples kept

    def test_s3_error_stops_before_any_work(self, repository, monkeypatch, site):
        s3 = FakeS3(get_error=FakeClientError("AccessDenied"))
        monkeypatch.setattr(mdes_s3, "make_client", lambda: s3)
        monkeypatch.setattr(settings, "mdes_store_s3_uri", URI)

        with pytest.raises(FakeClientError):
            refresh_mdes.main([])
        assert site.session.calls == []
        assert s3.puts == []

    def test_embedding_failure_exits_1_after_load(self, repository, fake_s3, site,
                                                  monkeypatch, capsys):
        class BrokenEmbedder(HashingEmbedder):
            def embed(self, texts):
                raise TimeoutError("synthetic timeout")

        monkeypatch.setattr(refresh_mdes, "get_embedder", lambda *a: BrokenEmbedder())

        assert refresh_mdes.main([]) == 1

        assert "Embeddings stopped partway" in capsys.readouterr().out
        assert repository.count("mdes", ACTIVE) == 2

    def test_missing_model_is_skipped(self, repository, fake_s3, site, monkeypatch, capsys):
        def missing(*a):
            raise refresh_mdes.EmbeddingModelNotFoundError("model not downloaded")

        monkeypatch.setattr(refresh_mdes, "get_embedder", missing)

        assert refresh_mdes.main([]) == 0
        assert "Embeddings skipped" in capsys.readouterr().out

    def test_delay_below_one_second_is_refused(self):
        with pytest.raises(SystemExit):
            refresh_mdes.main(["--delay", "0.5"])

    def test_options_reach_collector(self, repository, monkeypatch, capsys):
        seen = {}

        def fake_collect(client, store, *, window_days, max_jobs):
            seen.update(window_days=window_days, max_jobs=max_jobs, delay=client.delay,
                        budget=client.budget)
            return mdes_wings.CollectReport()

        monkeypatch.setattr(refresh_mdes, "collect", fake_collect)
        monkeypatch.setattr(refresh_mdes, "PoliteClient",
                            lambda delay, budget: type("C", (), {"delay": delay,
                                                                 "budget": budget})())

        refresh_mdes.main(["--window-days", "5", "--max-jobs", "40", "--delay", "3",
                           "--budget", "200", "--no-embeddings"])

        assert seen == {"window_days": 5, "max_jobs": 40, "delay": 3.0, "budget": 200}

    def test_defaults(self, repository, monkeypatch):
        seen = {}

        def fake_collect(client, store, *, window_days, max_jobs):
            seen.update(window_days=window_days, max_jobs=max_jobs)
            return mdes_wings.CollectReport()

        monkeypatch.setattr(refresh_mdes, "collect", fake_collect)
        monkeypatch.setattr(refresh_mdes, "PoliteClient", lambda delay, budget: None)

        refresh_mdes.main(["--no-embeddings"])

        assert seen == {"window_days": 3, "max_jobs": 3000}


# -- sync_jobs with the S3 copy --------------------------------------------------------------


@pytest.mark.usefixtures("hashing")
class TestSyncJobsFromS3:
    def test_downloads_missing_file(self, repository, fake_s3, store_file, capsys):
        fake_s3.objects[(BUCKET, KEY)] = jsonl(recent_record("900001"))

        assert sync_jobs.main(["--source", "mdes", "--force", "--no-embeddings"]) == 0

        assert store_file.exists()
        assert fake_s3.gets == [(BUCKET, KEY)]
        assert repository.count("mdes", ACTIVE) == 1
        assert repository.count("fixture", ACTIVE) == 0
        assert "Downloaded the collected MDES jobs from S3" in capsys.readouterr().out

    def test_existing_local_file_is_used(self, repository, fake_s3, store_file):
        CollectionStore(store_file).add(recent_record("900002"))
        fake_s3.objects[(BUCKET, KEY)] = jsonl(recent_record("900001"))

        assert sync_jobs.main(["--source", "mdes", "--force", "--no-embeddings"]) == 0

        assert fake_s3.gets == []
        assert sorted(CollectionStore(store_file).records) == ["900002"]

    def test_missing_in_s3_fails_the_sync(self, repository, fake_s3, capsys):
        assert sync_jobs.main(["--source", "mdes", "--force", "--no-embeddings"]) == 1

        out = capsys.readouterr().out
        assert "No collected MDES jobs in S3 yet" in out and "Sync failed" in out

    def test_fixture_source_never_reaches_s3(self, fake_s3):
        assert sync_jobs.main(["--source", "fixture", "--force", "--no-embeddings"]) == 0
        assert fake_s3.gets == []

    def test_skipped_sync_does_not_download(self, repository, fake_s3):
        fake_s3.objects[(BUCKET, KEY)] = jsonl(recent_record("900001"))
        assert sync_jobs.main(["--source", "mdes", "--no-embeddings"]) == 0
        fake_s3.gets.clear()
        sync_jobs.mdes_store_path().unlink()

        # Within the sync interval: skipped, so nothing is downloaded
        assert sync_jobs.main(["--source", "mdes", "--no-embeddings"]) == 0
        assert fake_s3.gets == []
