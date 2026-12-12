#!/usr/bin/env python3
"""
Load or refresh jobs in the local database.

Skips the run if the source was synced successfully within JOB_SYNC_INTERVAL_HOURS,
unless --force is given.

Usage:
    python scripts/sync_jobs.py                 # the source in JOB_SOURCE (default: fixture)
    python scripts/sync_jobs.py --force
    python scripts/sync_jobs.py --source mdes   # postings collected by collect_mdes.py
                                                # (downloaded from MDES_STORE_S3_URI if the
                                                # local file is missing)
    python scripts/sync_jobs.py --force --embedder bedrock   # Titan vectors on Bedrock
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402
from jobconnect.jobs.ingest import ingest  # noqa: E402
from jobconnect.jobs.models import ACTIVE  # noqa: E402
from jobconnect.jobs.repository import JobRepository  # noqa: E402
from jobconnect.jobs.sources import mdes_s3  # noqa: E402
from jobconnect.jobs.sources.base import JobSource  # noqa: E402
from jobconnect.jobs.sources.fixture_source import FixtureJobSource  # noqa: E402
from jobconnect.jobs.sources.mdes_wings import MdesWingsSource  # noqa: E402
from jobconnect.matching.embeddings import (  # noqa: E402
    PROVIDERS,
    EmbeddingModelNotFoundError,
    get_embedder,
    refresh_job_embeddings,
)


def mdes_store_path() -> Path:
    path = Path(settings.mdes_store_path)
    return path if path.is_absolute() else settings.project_root / path


def build_source(name: str, fixture_file: Path = None) -> JobSource:
    if name == "fixture":
        return FixtureJobSource(fixture_file)
    if name == "mdes":
        return MdesWingsSource(mdes_store_path())
    raise SystemExit(f"Unknown source {name!r}")


def fetch_mdes_store() -> None:
    """A fresh container has no collected file: copy it from MDES_STORE_S3_URI if set."""
    path = mdes_store_path()
    if path.exists() or not settings.mdes_store_s3_uri:
        return
    if mdes_s3.download_store(settings.mdes_store_s3_uri, path):
        print("Downloaded the collected MDES jobs from S3")
    else:
        print("No collected MDES jobs in S3 yet")


def refresh_embeddings(repository: JobRepository, args) -> int:
    """Compute vectors for active jobs that have none or whose text changed."""
    if args.no_embeddings:
        return 0
    try:
        embedder = get_embedder(args.embedder)
        computed = refresh_job_embeddings(repository, embedder)
        print(f"Embeddings ({embedder.name}): {computed} computed")
    except EmbeddingModelNotFoundError as e:
        print(f"Embeddings skipped: {e}")
    except Exception as e:  # throttling, timeout, network
        print(f"Embeddings stopped partway: {type(e).__name__}: {e}\n"
              "Vectors computed so far are saved; run the sync again to finish.")
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Load or refresh jobs in the local database")
    parser.add_argument("--source", default=settings.job_source, choices=["fixture", "mdes"])
    parser.add_argument("--fixture-file", type=Path, help="alternate fixture JSON file")
    parser.add_argument("--database-url", help=f"default: {settings.database_url}")
    parser.add_argument("--force", action="store_true", help="ignore the sync interval")
    parser.add_argument("--no-embeddings", action="store_true",
                        help="skip computing job embeddings after the sync")
    parser.add_argument("--embedder", choices=PROVIDERS,
                        help=f"embedding provider (default: {settings.embedding_provider})")
    args = parser.parse_args(argv)

    repository = JobRepository.from_url(args.database_url)
    source = build_source(args.source, args.fixture_file)

    last = repository.last_successful_sync(source.name)
    interval = timedelta(hours=settings.job_sync_interval_hours)
    if last and not args.force and datetime.now(timezone.utc) - last.finished_at < interval:
        print(
            f"Skipped: '{source.name}' synced at {last.finished_at:%Y-%m-%d %H:%M} UTC, "
            f"within the {settings.job_sync_interval_hours}h interval. Use --force to run now."
        )
        # Vectors that an earlier run could not finish are still computed
        return refresh_embeddings(repository, args)

    if args.source == "mdes":
        fetch_mdes_store()
    report = ingest(source, repository)
    if not report.succeeded:
        print(f"Sync failed, nothing was changed.\n{report.error}")
        return 1

    print(f"Synced '{report.source}' (full snapshot: {report.full_snapshot})")
    for name in ("fetched", "created", "updated", "unchanged", "duplicates", "failed",
                 "deactivated", "reactivated"):
        print(f"  {name:12} {getattr(report, name)}")
    for failure in report.failures:
        print(f"  skipped: {failure}")
    if source.name != "fixture":
        # Real postings replace the synthetic samples
        retired = repository.retire_source("fixture")
        if retired:
            print(f"  retired {retired} sample (fixture) jobs")
    print(
        f"Database: {repository.count(source.name)} jobs, "
        f"{repository.count(source.name, ACTIVE)} active"
    )

    return refresh_embeddings(repository, args)


if __name__ == "__main__":
    sys.exit(main())
