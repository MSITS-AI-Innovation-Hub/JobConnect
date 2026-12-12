#!/usr/bin/env python3
"""
Send the weekly job email to every opted-in user (docs/ACCOUNTS_PLAN.md).

Meant to run once a week as a scheduled task, not inside the web server. Uses the stored
profiles, so no resume is read again and the AI reader is not called.

Usage:
    python scripts/send_digests.py                 # preview: write emails to var/outbox
    python scripts/send_digests.py --send          # send with EMAIL_SENDER, record what was sent
    python scripts/send_digests.py --user <id>     # one user only

Needs ACCOUNTS_ENABLED=true. Real email (EMAIL_SENDER=ses) is held for users whose jobs
include sample postings unless --allow-sample-jobs is given.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.accounts.digest import MAX_JOBS, run_digests  # noqa: E402
from jobconnect.accounts.email import OutboxSender, get_sender  # noqa: E402
from jobconnect.api.services import build_services  # noqa: E402
from jobconnect.config import settings  # noqa: E402
from jobconnect.observability.log_config import configure_logging  # noqa: E402

MIN_DAYS_BETWEEN = 6


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--send", action="store_true",
                        help="Send with EMAIL_SENDER and record the jobs sent (default: preview)")
    parser.add_argument("--user", help="Only this user id")
    parser.add_argument("--max-jobs", type=int, default=MAX_JOBS)
    parser.add_argument("--allow-sample-jobs", action="store_true",
                        help="Let real email include sample (synthetic) jobs, for test accounts")
    args = parser.parse_args()

    configure_logging()
    logging.getLogger("jobconnect").setLevel(logging.INFO)
    if not settings.accounts_enabled:
        print("ACCOUNTS_ENABLED is not true; nothing to do.", file=sys.stderr)
        return 1

    if args.send:
        sender = get_sender()
        if not settings.public_base_url:
            print("PUBLIC_BASE_URL is required to send (it is used for unsubscribe links).",
                  file=sys.stderr)
            return 1
        base_url = settings.public_base_url
    else:
        sender = OutboxSender(Path(settings.email_outbox_dir))
        base_url = settings.public_base_url or "http://localhost:8000"

    services = build_services()
    # A real send skips anyone emailed in the last 6 days, so a retried or doubled weekly
    # run never emails a person twice
    summary = run_digests(services, sender, base_url, record=args.send,
                          allow_sample_jobs=args.allow_sample_jobs, max_jobs=args.max_jobs,
                          only_user=args.user,
                          min_days_between=MIN_DAYS_BETWEEN if args.send else None)
    mode = "sent" if args.send else f"previewed in {settings.email_outbox_dir}"
    print(f"{summary.users} opted-in users: {summary.sent} emails {mode}, "
          f"{summary.no_new_jobs} with no new jobs, {summary.held_sample_jobs} held "
          f"(sample jobs), {summary.skipped_recent} emailed in the last {MIN_DAYS_BETWEEN} "
          f"days, {summary.failed} failed")
    return 0 if summary.failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
