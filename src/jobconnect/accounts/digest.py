"""
The weekly job email: pick new matching jobs for each opted-in user from their stored
profile (no resume is read again), render the email, send it, and remember what was sent.

Run by scripts/send_digests.py on a schedule. Scores are shown as Strong / Good / Fair
labels, not percentages: the score is a match score, not a chance of being hired.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from typing import List, Optional

from jobconnect.accounts.email import EmailSender, OutgoingEmail
from jobconnect.accounts.models import UserRow
from jobconnect.api.schemas import MAX_RESULTS_LIMIT, CandidateProfile, JobMatch
from jobconnect.matching.explain import NOTICE, join_words
from jobconnect.matching.rank import MEANING_UNAVAILABLE

logger = logging.getLogger("jobconnect.accounts")

# Starting thresholds, like the ranking weights; revisit with real jobs and feedback
STRONG_MATCH, GOOD_MATCH = 0.75, 0.60
# Jobs below this score are never emailed
MIN_SCORE = 0.50
MAX_JOBS = 5


def match_label(score: float) -> str:
    if score >= STRONG_MATCH:
        return "Strong match"
    if score >= GOOD_MATCH:
        return "Good match"
    return "Fair match"


class MeaningScoreUnavailableError(RuntimeError):
    """The ranking had no meaning score, so this week's email should wait for a later run."""


def pick_jobs(services, user: UserRow, profile: CandidateProfile, already_sent: set,
              max_jobs: int = MAX_JOBS, skip_sample_jobs: bool = False,
              require_meaning: bool = False) -> List[JobMatch]:
    """
    The best active jobs for the profile that were not emailed to this user before.
    With skip_sample_jobs, synthetic postings are left out before the top ones are picked,
    so one sample job cannot hold back real ones. With require_meaning, a ranking made
    without the meaning score (Bedrock down) raises instead of picking weaker jobs that
    would then count as sent.
    """
    from jobconnect.api.recommendation_routes import _recommend

    # Rank deep enough that jobs already sent cannot crowd out new ones
    depth = max(MAX_RESULTS_LIMIT, len(already_sent) + max_jobs)
    result = _recommend(services, profile, depth, user.digest_location,
                        user.digest_include_remote, user.digest_remote_only)
    if require_meaning and MEANING_UNAVAILABLE in result.warnings:
        raise MeaningScoreUnavailableError("ranked without the meaning score")
    fresh = [m for m in result.matches
             if m.job.id not in already_sent and m.job.status == "active"
             and m.score >= MIN_SCORE and not (skip_sample_jobs and m.job.is_synthetic)]
    return fresh[:max_jobs]


def _why(match: JobMatch) -> str:
    if match.matched_skills:
        skills = match.matched_skills[:4]
        return f"Matches your skills: {join_words(skills)}."
    return match.explanation.split(". ")[0].rstrip(".") + "."


# How stored job types read in an email ("full-or-part-time" is "full or part time")
_TYPE_WORDS = {"full-or-part-time": "full or part time"}


def _tags(match: JobMatch) -> List[str]:
    job = match.job
    kind = _TYPE_WORDS.get(job.employment_type or "", job.employment_type)
    tags = [t for t in (job.location, kind, job.remote_type) if t]
    if job.is_synthetic:
        tags.append("Sample data")
    return tags


def _first_name(user: UserRow) -> str:
    return (user.name or "").split(" ")[0] or "there"


def render_digest(user: UserRow, matches: List[JobMatch], unsubscribe_url: str,
                  data_as_of: Optional[datetime] = None) -> tuple:
    """Subject, HTML, and plain text for one user's weekly email."""
    count = len(matches)
    top = matches[0].job.title
    subject = (f"New job match: {top}" if count == 1
               else f"{count} new job matches, including {top}")
    updated = f"Jobs updated {data_as_of:%b %d, %Y}." if data_as_of else ""
    intro = (f"Hi {_first_name(user)}, here is 1 new job that matches your resume."
             if count == 1 else
             f"Hi {_first_name(user)}, here are {count} new jobs that match your resume.")

    cards = []
    for m in matches:
        job = m.job
        tags = "".join(
            f'<span style="display:inline-block;margin:0 6px 6px 0;padding:3px 8px;'
            f'border-radius:4px;background:#f1f3f5;color:#333;font-size:13px">{escape(t)}</span>'
            for t in _tags(m))
        button = (f'<a href="{escape(job.apply_url, quote=True)}" style="display:inline-block;'
                  f'padding:10px 18px;border-radius:6px;background:#0b6e4f;color:#ffffff;'
                  f'font-weight:600;font-size:14px;text-decoration:none">View and apply</a>'
                  if job.apply_url else "")
        cards.append(f"""
<tr><td style="padding:0 24px 16px">
 <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
        style="border:1px solid #dde1e6;border-radius:8px">
  <tr><td style="padding:16px">
   <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
    <td style="font-size:14px;font-weight:600;color:#333">{escape(job.company or "")}</td>
    <td align="right"><span style="padding:4px 10px;border-radius:12px;background:#e6f4ee;
        color:#0b6e4f;font-size:13px;font-weight:600">{match_label(m.score)}</span></td>
   </tr></table>
   <div style="margin:8px 0;font-size:18px;font-weight:700;color:#111">{escape(job.title)}</div>
   <div>{tags}</div>
   <div style="margin:6px 0 14px;font-size:14px;color:#444">{escape(_why(m))}</div>
   {button}
  </td></tr>
 </table>
</td></tr>""")

    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{escape(subject)}</title></head>
<body style="margin:0;padding:0;background:#f4f5f7;font-family:Arial,Helvetica,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
       style="background:#f4f5f7"><tr><td align="center" style="padding:24px 12px">
 <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
        style="max-width:600px;background:#ffffff;border-radius:10px">
  <tr><td style="padding:24px 24px 8px;font-size:22px;font-weight:700;color:#0b6e4f">
   JobConnect</td></tr>
  <tr><td style="padding:0 24px 20px;font-size:16px;color:#222">{escape(intro)}</td></tr>
  {"".join(cards)}
  <tr><td style="padding:8px 24px 24px;font-size:12px;color:#666;line-height:1.5">
   {escape(NOTICE)} {escape(updated)}<br><br>
   You get this email because you turned on weekly job emails in JobConnect.
   <a href="{escape(unsubscribe_url, quote=True)}" style="color:#666">Unsubscribe</a>
  </td></tr>
 </table>
</td></tr></table>
</body></html>"""

    lines = [intro, ""]
    for m in matches:
        job = m.job
        lines += [f"{job.title} - {job.company or ''} ({match_label(m.score)})",
                  " | ".join(_tags(m)), _why(m)]
        if job.apply_url:
            lines.append(f"Apply: {job.apply_url}")
        lines.append("")
    lines += [NOTICE + (" " + updated if updated else ""), "",
              f"Unsubscribe: {unsubscribe_url}"]
    return subject, html, "\n".join(lines)


@dataclass
class DigestSummary:
    users: int = 0
    sent: int = 0
    no_new_jobs: int = 0
    held_sample_jobs: int = 0
    failed: int = 0
    skipped_recent: int = 0  # emailed within min_days_between
    sent_user_ids: List[str] = field(default_factory=list)


def run_digests(services, sender: EmailSender, base_url: str, *, record: bool,
                allow_sample_jobs: bool = False, max_jobs: int = MAX_JOBS,
                only_user: Optional[str] = None,
                min_days_between: Optional[float] = None) -> DigestSummary:
    """
    Build and send one email per opted-in user. With record=False (a preview), nothing is
    marked as sent, so the same jobs show up again next time.

    Real email (SES) never includes sample jobs unless allow_sample_jobs: made-up postings
    must not reach real people. A user whose only new matches are sample jobs is held.

    With min_days_between (scheduled sends), a user emailed more recently than that is
    skipped, so a retried or doubled run does not email anyone twice.

    One user's failure (a deleted resume, a ranking error, a rejected address) is logged and
    counted, and the run goes on with the next user.
    """
    accounts = services.accounts
    last_sync = services.repository.last_successful_sync()
    data_as_of = last_sync.finished_at if last_sync else None
    hold_samples = sender.sends_real_email and not allow_sample_jobs
    summary = DigestSummary()
    for user in accounts.digest_users():
        if only_user and user.id != only_user:
            continue
        summary.users += 1
        try:
            outcome = _send_one(services, sender, user, base_url, data_as_of, record=record,
                                hold_samples=hold_samples, max_jobs=max_jobs,
                                min_days_between=min_days_between)
        except Exception as e:
            outcome = "failed"
            logger.warning("digest_failed user=%s error=%s", user.id, type(e).__name__)
        if outcome == "sent":
            summary.sent += 1
            summary.sent_user_ids.append(user.id)
        elif outcome == "no_new_jobs":
            summary.no_new_jobs += 1
        elif outcome == "held":
            summary.held_sample_jobs += 1
        elif outcome == "recent":
            summary.skipped_recent += 1
        else:
            summary.failed += 1
    logger.info("digest_run users=%d sent=%d no_new_jobs=%d held=%d recent=%d failed=%d",
                summary.users, summary.sent, summary.no_new_jobs, summary.held_sample_jobs,
                summary.skipped_recent, summary.failed)
    return summary


def _send_one(services, sender: EmailSender, user: UserRow, base_url: str,
              data_as_of: Optional[datetime], *, record: bool, hold_samples: bool,
              max_jobs: int, min_days_between: Optional[float]) -> str:
    """Email one user. Returns sent, no_new_jobs, held, recent, or failed."""
    accounts = services.accounts
    claim = record and min_days_between is not None
    cutoff = (datetime.now(timezone.utc) - timedelta(days=min_days_between)) if claim else None
    if claim and user.last_digest_at is not None and user.last_digest_at >= cutoff:
        return "recent"  # checked again atomically before sending
    resume = accounts.get_resume(user.id)
    if resume is None:  # deleted since the user list was read
        return "no_new_jobs"
    already_sent = accounts.sent_job_ids(user.id)
    matches = pick_jobs(services, user, resume.profile, already_sent, max_jobs,
                        skip_sample_jobs=hold_samples, require_meaning=record)
    if not matches:
        if hold_samples and pick_jobs(services, user, resume.profile, already_sent, 1):
            logger.info("digest_held user=%s reason=sample_jobs", user.id)
            return "held"
        return "no_new_jobs"

    if claim and not accounts.claim_digest(user.id, cutoff):
        return "recent"

    unsubscribe_url = f"{base_url.rstrip('/')}/unsubscribe?token={user.unsubscribe_token}"
    subject, html, text = render_digest(user, matches, unsubscribe_url, data_as_of)
    try:
        sender.send(OutgoingEmail(user_id=user.id, to=user.email, subject=subject,
                                  html=html, text=text, unsubscribe_url=unsubscribe_url))
    except Exception as e:  # one bad address or throttling must not stop the rest
        logger.warning("digest_failed user=%s error=%s", user.id, type(e).__name__)
        if claim:
            accounts.release_digest(user.id, user.last_digest_at)
        return "failed"
    if record:
        try:
            accounts.record_digest(user.id, [m.job.id for m in matches])
        except Exception as e:  # the email went out; the same jobs may come again
            logger.error("digest_record_failed user=%s error=%s", user.id, type(e).__name__)
    return "sent"
