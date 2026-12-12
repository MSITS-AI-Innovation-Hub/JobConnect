"""
Reads and writes for users, their stored resume, the weekly email log, and saved jobs.
"""

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, List, Optional, Set

from sqlalchemy import Engine, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from jobconnect.accounts.models import DigestSentRow, SavedJobRow, UserResumeRow, UserRow
from jobconnect.api.schemas import CandidateProfile
from jobconnect.jobs.models import Base

# Where the user is with a saved job, in the order the tracker shows them
SAVED_JOB_STATUSES = ("saved", "applied", "interviewing", "offer", "not_selected")
MAX_SAVED_JOBS = 200


class TooManySavedJobsError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class StoredResume:
    file_key: str
    file_sha256: str
    file_type: str
    file_size: int
    filename: str
    parsed_by: str
    profile: CandidateProfile
    edited: bool
    uploaded_at: datetime
    updated_at: datetime


def _to_resume(row: UserResumeRow) -> StoredResume:
    return StoredResume(
        file_key=row.file_key, file_sha256=row.file_sha256, file_type=row.file_type,
        file_size=row.file_size, filename=row.filename, parsed_by=row.parsed_by,
        profile=CandidateProfile.model_validate_json(row.profile_json), edited=row.edited,
        uploaded_at=row.uploaded_at, updated_at=row.updated_at,
    )


class AccountRepository:
    def __init__(self, engine: Engine):
        Base.metadata.create_all(engine)
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    # -- users ----------------------------------------------------------------

    def sign_in(self, google_sub: str, email: str, name: Optional[str]) -> UserRow:
        """Find the user by Google account id, or create them; refresh email and name."""
        try:
            return self._sign_in(google_sub, email, name)
        except IntegrityError:  # the same first sign-in arrived twice at once; one won
            return self._sign_in(google_sub, email, name)

    def _sign_in(self, google_sub: str, email: str, name: Optional[str]) -> UserRow:
        now = _now()
        with self._sessions.begin() as session:
            user = session.scalar(select(UserRow).where(UserRow.google_sub == google_sub))
            if user is None:
                user = UserRow(
                    id=str(uuid.uuid4()), google_sub=google_sub, created_at=now,
                    unsubscribe_token=secrets.token_urlsafe(32), digest_opt_in=False,
                    digest_include_remote=True, digest_remote_only=False,
                )
                session.add(user)
            user.email, user.name, user.last_login_at = email, name, now
            return user

    def get_user(self, user_id: str) -> Optional[UserRow]:
        with self._sessions() as session:
            return session.get(UserRow, user_id)

    def update_preferences(self, user_id: str, **changes) -> Optional[UserRow]:
        allowed = {"digest_opt_in", "digest_location", "digest_include_remote",
                   "digest_remote_only"}
        with self._sessions.begin() as session:
            user = session.get(UserRow, user_id)
            if user is None:
                return None
            for key, value in changes.items():
                if key in allowed:
                    setattr(user, key, value)
            return user

    def unsubscribe(self, token: str) -> bool:
        with self._sessions.begin() as session:
            user = session.scalar(select(UserRow).where(UserRow.unsubscribe_token == token))
            if user is None:
                return False
            user.digest_opt_in = False
            return True

    def digest_users(self) -> List[UserRow]:
        """Opted-in users who have a stored resume."""
        with self._sessions() as session:
            return list(session.scalars(
                select(UserRow).join(UserResumeRow, UserResumeRow.user_id == UserRow.id)
                .where(UserRow.digest_opt_in.is_(True)).order_by(UserRow.id)
            ))

    def delete_user(self, user_id: str) -> Optional[str]:
        """Delete the user and everything kept about them. Returns the resume file key."""
        with self._sessions.begin() as session:
            resume = session.get(UserResumeRow, user_id)
            key = resume.file_key if resume else None
            session.execute(delete(DigestSentRow).where(DigestSentRow.user_id == user_id))
            session.execute(delete(SavedJobRow).where(SavedJobRow.user_id == user_id))
            session.execute(delete(UserResumeRow).where(UserResumeRow.user_id == user_id))
            session.execute(delete(UserRow).where(UserRow.id == user_id))
            return key

    # -- resume ---------------------------------------------------------------

    def get_resume(self, user_id: str) -> Optional[StoredResume]:
        with self._sessions() as session:
            row = session.get(UserResumeRow, user_id)
            return _to_resume(row) if row else None

    def save_resume(self, user_id: str, *, file_key: str, file_sha256: str, file_type: str,
                    file_size: int, filename: str, parsed_by: str, profile: CandidateProfile,
                    edited: bool = False) -> Optional[str]:
        """
        Store the current resume. Returns the previous file key if it changed. Raises
        LookupError if the user was deleted meanwhile, so an upload that finishes after the
        account was deleted cannot bring its data back.
        """
        now = _now()
        with self._sessions.begin() as session:
            if session.get(UserRow, user_id) is None:
                raise LookupError("The user no longer exists")
            row = session.get(UserResumeRow, user_id)
            old_key = row.file_key if row and row.file_key != file_key else None
            if row is None:
                row = UserResumeRow(user_id=user_id)
                session.add(row)
            row.file_key, row.file_sha256, row.file_type = file_key, file_sha256, file_type
            row.file_size, row.filename, row.parsed_by = file_size, filename, parsed_by
            row.profile_json, row.edited = profile.model_dump_json(), edited
            row.uploaded_at, row.updated_at = now, now
            return old_key

    def update_profile(self, user_id: str, profile: CandidateProfile) -> Optional[StoredResume]:
        """Save the user's corrections to the profile."""
        with self._sessions.begin() as session:
            row = session.get(UserResumeRow, user_id)
            if row is None:
                return None
            row.profile_json, row.edited, row.updated_at = profile.model_dump_json(), True, _now()
            return _to_resume(row)

    def delete_resume(self, user_id: str, file_key: Optional[str] = None) -> Optional[str]:
        """
        Delete the stored resume and return its file key. With file_key, only if that is
        still the current file (a newer upload is kept).
        """
        with self._sessions.begin() as session:
            row = session.get(UserResumeRow, user_id)
            if row is None or (file_key is not None and row.file_key != file_key):
                return None
            session.delete(row)
            return row.file_key

    # -- weekly email log -----------------------------------------------------

    def sent_job_ids(self, user_id: str) -> Set[str]:
        with self._sessions() as session:
            return set(session.scalars(
                select(DigestSentRow.job_id).where(DigestSentRow.user_id == user_id)))

    def claim_digest(self, user_id: str, not_since: datetime) -> bool:
        """
        Mark this week's email as being sent, unless one went out after not_since. Two runs
        at once (or a retried run) cannot both email the same user: only one claim succeeds.
        """
        with self._sessions.begin() as session:
            result = session.execute(
                update(UserRow)
                .where(UserRow.id == user_id,
                       or_(UserRow.last_digest_at.is_(None), UserRow.last_digest_at < not_since))
                .values(last_digest_at=_now())
            )
            return result.rowcount == 1

    def release_digest(self, user_id: str, previous: Optional[datetime]) -> None:
        """Undo a claim whose email could not be sent, so the next run tries again."""
        with self._sessions.begin() as session:
            session.execute(update(UserRow).where(UserRow.id == user_id)
                            .values(last_digest_at=previous))

    def record_digest(self, user_id: str, job_ids: Iterable[str]) -> None:
        now = _now()
        with self._sessions.begin() as session:
            for job_id in job_ids:
                session.merge(DigestSentRow(user_id=user_id, job_id=job_id, sent_at=now))
            user = session.get(UserRow, user_id)
            if user is not None:
                user.last_digest_at = now

    # -- saved jobs -----------------------------------------------------------

    def saved_jobs(self, user_id: str) -> List[SavedJobRow]:
        """The user's saved jobs, most recently changed first."""
        with self._sessions() as session:
            return list(session.scalars(
                select(SavedJobRow).where(SavedJobRow.user_id == user_id)
                .order_by(SavedJobRow.updated_at.desc(), SavedJobRow.job_id)))

    def saved_job(self, user_id: str, job_id: str) -> Optional[SavedJobRow]:
        with self._sessions() as session:
            return session.get(SavedJobRow, (user_id, job_id))

    def save_job(self, user_id: str, job_id: str, *, status: str, note: Optional[str],
                 title: str, company: Optional[str], location: Optional[str],
                 score: Optional[float]) -> SavedJobRow:
        """
        Save a job or change its status and note. The copied title, company, location, and
        score are set only when the job is first saved. Raises LookupError if the user no
        longer exists, TooManySavedJobsError at the limit.
        """
        if status not in SAVED_JOB_STATUSES:
            raise ValueError(f"Unknown status: {status}")
        now = _now()
        with self._sessions.begin() as session:
            if session.get(UserRow, user_id) is None:
                raise LookupError("The user no longer exists")
            row = session.get(SavedJobRow, (user_id, job_id))
            if row is None:
                count = session.scalar(select(func.count()).select_from(SavedJobRow)
                                       .where(SavedJobRow.user_id == user_id))
                if count >= MAX_SAVED_JOBS:
                    raise TooManySavedJobsError()
                row = SavedJobRow(user_id=user_id, job_id=job_id, title=title, company=company,
                                  location=location, score=score, saved_at=now)
                session.add(row)
            row.status, row.note, row.updated_at = status, note, now
            return row

    def unsave_job(self, user_id: str, job_id: str) -> bool:
        with self._sessions.begin() as session:
            result = session.execute(delete(SavedJobRow).where(
                SavedJobRow.user_id == user_id, SavedJobRow.job_id == job_id))
            return result.rowcount > 0
