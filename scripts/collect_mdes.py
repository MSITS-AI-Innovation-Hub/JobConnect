#!/usr/bin/env python3
"""
Collect the newest job postings from the MDES job search into data/mdes/collected.jsonl.

MDES approved this for JobConnect (reported by the project lead on 2026-11-17). The
collector is gentle on purpose: one request at a time with a pause, a request budget, and
it stops at the first error or maintenance page. Jobs already collected are never fetched
again, so a stopped run can simply be started again.

Then load what was collected into the database:

    python scripts/sync_jobs.py --source mdes --force

Usage:
    python scripts/collect_mdes.py                       # last 30 days, up to 3,000 new jobs
    python scripts/collect_mdes.py --max-jobs 50         # a small sample first
    python scripts/collect_mdes.py --window-days 2       # a daily top-up
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402
from jobconnect.jobs.sources.mdes_wings import (  # noqa: E402
    DEFAULT_BUDGET,
    DEFAULT_DELAY_SECONDS,
    DEFAULT_MAX_JOBS,
    DEFAULT_WINDOW_DAYS,
    SEARCH_LETTERS,
    CollectionStore,
    PoliteClient,
    collect,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS,
                        help="only postings from the last N days")
    parser.add_argument("--max-jobs", type=int, default=DEFAULT_MAX_JOBS,
                        help="most new jobs to collect in this run")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS,
                        help="seconds between requests (at least 1)")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET,
                        help="most requests in this run")
    parser.add_argument("--letters", default="".join(SEARCH_LETTERS),
                        help="title search letters, in order")
    parser.add_argument("--store", type=Path, default=Path(settings.mdes_store_path),
                        help="JSON Lines file of collected jobs")
    args = parser.parse_args()
    if args.delay < 1:
        parser.error("--delay must be at least 1 second")

    store_path = args.store if args.store.is_absolute() else settings.project_root / args.store
    store = CollectionStore(store_path)
    print(f"Collecting into {store_path} ({len(store)} jobs already there); "
          f"last {args.window_days} days, up to {args.max_jobs} new jobs, "
          f"{args.delay}s between requests, budget {args.budget} requests")
    client = PoliteClient(delay=args.delay, budget=args.budget)
    report = collect(
        client, store, window_days=args.window_days, max_jobs=args.max_jobs,
        letters=tuple(args.letters),
        on_progress=lambda r: print(f"  {r.new} new jobs so far ({r.requests} requests)",
                                    flush=True),
    )
    print(f"Listed {report.listed} recent jobs: {report.new} new, "
          f"{report.already_had} already collected. {report.requests} requests.")
    if report.pruned:
        print(f"Dropped {report.pruned} jobs posted too long ago.")
    if report.stopped:
        print(f"Stopped early: {report.stopped}. Run again to continue.")
    print(f"The file now holds {len(store)} jobs. Load them with: "
          "python scripts/sync_jobs.py --source mdes --force")
    return 0


if __name__ == "__main__":
    sys.exit(main())
