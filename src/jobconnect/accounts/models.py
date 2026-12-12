"""
Database tables for signed-in users, their stored resume, the jobs already emailed, and the
jobs they saved to track.

They share the job database's metadata, so the same DATABASE_URL holds everything.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from jobconnect.jobs.models import Base, UTCDateTime


class UserRow(Base):
    """A person who signed in with Google."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    google_sub: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(320))
    name: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_login_at: Mapped[datetime] = mapped_column(UTCDateTime)

    # Weekly email preferences; off until the user opts in
    digest_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    digest_location: Mapped[Optional[str]] = mapped_column(String(100))
    digest_include_remote: Mapped[bool] = mapped_column(Boolean, default=True)
    digest_remote_only: Mapped[bool] = mapped_column(Boolean, default=False)
    unsubscribe_token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    last_digest_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime)


class UserResumeRow(Base):
    """The user's current resume: where the file is, and the profile read from it."""

    __tablename__ = "user_resumes"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    file_key: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64))
    file_type: Mapped[str] = mapped_column(String(10))
    file_size: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(255))
    # Which reader produced the profile, e.g. "rule_based" or "bedrock_llm:<model>:<version>"
    parsed_by: Mapped[str] = mapped_column(String(255))
    profile_json: Mapped[str] = mapped_column(Text)
    # True once the user corrected the profile; corrections are kept on re-upload of the file
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class DigestSentRow(Base):
    """A job already sent to a user in a weekly email, so it is not sent again."""

    __tablename__ = "digest_sent"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime)


class SavedJobRow(Base):
    """
    A job the user saved, and where they are with it (saved, applied, interviewing...).
    Title, company, and location are copied when saved, so the list still reads well after
    the posting closes or is removed.
    """

    __tablename__ = "saved_jobs"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    note: Mapped[Optional[str]] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500))
    company: Mapped[Optional[str]] = mapped_column(String(500))
    location: Mapped[Optional[str]] = mapped_column(String(255))
    # Match score when saved (0-1), for the label on the list; None if saved without one
    score: Mapped[Optional[float]] = mapped_column(Float)
    saved_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)
