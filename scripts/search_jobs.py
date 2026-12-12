#!/usr/bin/env python3
"""
Search jobs stored by scripts/sync_jobs.py.

Usage:
    python scripts/search_jobs.py nurse
    python scripts/search_jobs.py "data analyst" "data scientist" --location Jackson
    python scripts/search_jobs.py truck --location Meridian --no-remote
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.jobs.repository import JobRepository  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Search stored jobs by keyword and location")
    parser.add_argument("keywords", nargs="*", help="match any of these words or phrases")
    parser.add_argument("--location", help="city or county text, e.g. Jackson")
    parser.add_argument("--no-remote", action="store_true", help="exclude remote jobs")
    parser.add_argument("--remote-only", action="store_true")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--database-url")
    args = parser.parse_args()

    repository = JobRepository.from_url(args.database_url)
    if repository.count() == 0:
        print("No jobs stored yet. Run: python scripts/sync_jobs.py")
        return 1

    jobs = repository.search(
        args.keywords,
        location=args.location,
        include_remote=not args.no_remote,
        remote_only=args.remote_only,
        limit=args.limit,
    )
    for job in jobs:
        tags = ", ".join(t for t in (job.employment_type, job.remote_type, job.soc_code) if t)
        print(f"{job.title} | {job.company} | {job.location}  [{tags}]")
        print(f"    {job.apply_url}")
    note = " (synthetic data)" if any(j.is_synthetic for j in jobs) else ""
    print(f"\n{len(jobs)} job(s) found{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
