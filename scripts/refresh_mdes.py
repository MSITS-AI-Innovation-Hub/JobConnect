#!/usr/bin/env python3
"""
Daily MDES refresh: collect the newest postings, keep the file in S3, load the database.

Meant to run once a day as a scheduled AWS task (the API image with this command). Steps:
1. Download the collected postings file from MDES_STORE_S3_URI, if set (a missing object
   means a first run: it starts from the local file, or empty).
2. Collect the newest postings from the MDES job search (see scripts/collect_mdes.py; the
   same gentle limits apply), unless --no-collect.
3. Upload the file back to S3 if anything changed, even when the collector stopped early,
   so the next run continues from there.
4. Load the file into the database (DATABASE_URL) and retire the synthetic sample jobs.
5. Compute embeddings for new or changed jobs (EMBEDDING_PROVIDER), unless --no-embeddings.

Exit code 0 on success; 1 if the load fails or embeddings stop partway (the load is kept).
Job postings are public; nothing here reads accounts, resumes, or email addresses.

Run it locally (without MDES_STORE_S3_URI it only uses the local file):

    python scripts/refresh_mdes.py
    python scripts/refresh_mdes.py --no-collect      # only load the file and embeddings
    python scripts/refresh_mdes.py --max-jobs 50 --no-embeddings
"""

import argparse
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402
from jobconnect.jobs.ingest import ingest  # noqa: E402
from jobconnect.jobs.models import ACTIVE  # noqa: E402
from jobconnect.jobs.repository import JobRepository  # noqa: E402
from jobconnect.jobs.sources import mdes_s3  # noqa: E402
from jobconnect.jobs.sources.mdes_wings import (  # noqa: E402
    DEFAULT_BUDGET,
    DEFAULT_DELAY_SECONDS,
    DEFAULT_MAX_JOBS,
    CollectionStore,
    MdesWingsSource,
    PoliteClient,
    collect,
)
from jobconnect.matching.embeddings import (  # noqa: E402
    EmbeddingModelNotFoundError,
    get_embedder,
    refresh_job_embeddings,
)

DEFAULT_WINDOW_DAYS = 3  # a daily top-up; a few days cover a missed run


def store_path() -> Path:
    """MDES_STORE_PATH, relative to the project root unless absolute."""
    path = Path(settings.mdes_store_path)
    return path if path.is_absolute() else settings.project_root / path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS,
                        help="only postings from the last N days")
    parser.add_argument("--max-jobs", type=int, default=DEFAULT_MAX_JOBS,
                        help="most new jobs to collect in this run")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS,
                        help="seconds between requests (at least 1)")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET,
                        help="most requests in this run")
    parser.add_argument("--no-collect", action="store_true",
                        help="skip collecting; only load the file")
    parser.add_argument("--no-embeddings", action="store_true",
                        help="skip computing job embeddings")
    args = parser.parse_args(argv)
    if args.delay < 1:
        parser.error("--delay must be at least 1 second")

    path = store_path()
    s3_uri = settings.mdes_store_s3_uri
    if s3_uri:
        mdes_s3.parse_s3_uri(s3_uri)  # a bad setting fails before any work
        if mdes_s3.download_store(s3_uri, path):
            print(f"Downloaded the collected jobs from S3 ({len(CollectionStore(path))} jobs)")
        elif path.exists():
            print(f"No file in S3 yet; starting from the local file "
                  f"({len(CollectionStore(path))} jobs)")
        else:
            print("No file in S3 yet; starting empty")

    if args.no_collect:
        print("Collecting skipped (--no-collect)")
    else:
        store = CollectionStore(path)
        print(f"Collecting: last {args.window_days} days, up to {args.max_jobs} new jobs, "
              f"{args.delay}s between requests, budget {args.budget} requests")
        try:
            report = collect(PoliteClient(delay=args.delay, budget=args.budget), store,
                             window_days=args.window_days, max_jobs=args.max_jobs)
        except Exception:
            # An unexpected error (e.g. a page that cannot be read): keep what was collected
            if s3_uri and path.exists():
                mdes_s3.upload_store(path, s3_uri)
                print("Collector failed; uploaded the file to S3 to keep its progress")
            raise
        print(f"Listed {report.listed} recent jobs: {report.new} new, "
              f"{report.already_had} already collected, {report.pruned} dropped as old. "
              f"{report.requests} requests.")
        if report.stopped:
            print(f"Collector stopped early: {report.stopped}")
        print(f"The file holds {len(store)} jobs")
        if s3_uri and (report.new or report.pruned):
            mdes_s3.upload_store(path, s3_uri)
            print("Uploaded the file to S3")
        elif s3_uri:
            print("Nothing changed; S3 not updated")

    repository = JobRepository.from_url(settings.database_url)
    report = ingest(MdesWingsSource(path), repository)
    if not report.succeeded:
        print(f"Load failed; the database was not changed.\n{report.error}")
        return 1
    print("Loaded 'mdes'")
    for name in ("fetched", "created", "updated", "unchanged", "duplicates", "failed",
                 "reactivated"):
        print(f"  {name:12} {getattr(report, name)}")
    retired = repository.retire_source("fixture")
    if retired:
        print(f"  retired {retired} sample (fixture) jobs")
    print(f"Database: {repository.count('mdes')} MDES jobs, "
          f"{repository.count('mdes', ACTIVE)} active")

    if args.no_embeddings:
        return 0
    try:
        embedder = get_embedder()
        computed = refresh_job_embeddings(repository, embedder)
        print(f"Embeddings ({embedder.name}): {computed} computed")
    except EmbeddingModelNotFoundError as e:
        print(f"Embeddings skipped: {e}")
    except Exception as e:  # throttling, timeout, network
        print(f"Embeddings stopped partway: {type(e).__name__}: {e}\n"
              "Vectors computed so far are saved; the next run finishes them.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
