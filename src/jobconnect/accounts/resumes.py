"""
Storing a signed-in user's resume, and skipping the AI reader when the same file comes back.

A stored profile is reused when the uploaded bytes have the same SHA-256 fingerprint and
either the user corrected the profile, or it was produced by the reader that would read it
now. A profile from the fallback reader (AI unavailable) does not count as AI-read, so the
file is read again once the AI reader works.
"""

import hashlib
import logging
import re
import threading
from pathlib import PurePath
from typing import Dict, Tuple

from jobconnect.accounts.file_store import FileStore, new_key
from jobconnect.accounts.repository import AccountRepository, StoredResume
from jobconnect.api.routes import ResumeUpload, parse_extracted
from jobconnect.api.schemas import CandidateProfile
from jobconnect.resumes.parse_profile import get_parser

logger = logging.getLogger("jobconnect.accounts")

# Change this when parsing improves enough that stored profiles should be read again
PROFILE_VERSION = "2026-11-15.2"  # .2: DOCX tables in order, Windows text decoding
RULE_BASED_KEY = f"RuleBasedParser:-:{PROFILE_VERSION}"
_UNSAFE_NAME_RE = re.compile(r"[\x00-\x1f\x7f\"\\]")


def current_parser_key() -> str:
    """The reader that would read a resume right now, with its model and version."""
    parser = get_parser()
    model = getattr(parser, "model_id", None) or "-"
    return f"{type(parser).__name__}:{model}:{PROFILE_VERSION}"


def produced_by(profile: CandidateProfile) -> str:
    """Which reader actually produced this profile (the AI reader may have fallen back)."""
    from jobconnect.resumes.bedrock_parser import FALLBACK_WARNING

    if FALLBACK_WARNING in profile.warnings:
        return RULE_BASED_KEY
    return current_parser_key()


def is_ai_read(parsed_by: str) -> bool:
    return parsed_by.startswith("BedrockLLMParser:")


def display_filename(name: str) -> str:
    """The uploaded name without folders or characters that would break a download header."""
    name = _UNSAFE_NAME_RE.sub("", PurePath(name or "").name).strip()
    return name[:255] or "resume"


def store_upload(accounts: AccountRepository, files: FileStore, user_id: str,
                 upload: ResumeUpload, filename: str) -> Tuple[StoredResume, bool]:
    """
    Save the upload as the user's current resume. Returns the stored resume and whether the
    previous profile was reused (no parsing, no AI cost).
    """
    # One upload at a time per user: a double click waits and then reuses the first result
    # instead of paying for a second read and leaving an extra file behind
    with _user_lock(user_id):
        return _store_upload(accounts, files, user_id, upload, filename)


_locks_guard = threading.Lock()
_user_locks: Dict[str, threading.Lock] = {}


def _user_lock(user_id: str) -> threading.Lock:
    with _locks_guard:
        return _user_locks.setdefault(user_id, threading.Lock())


def _store_upload(accounts: AccountRepository, files: FileStore, user_id: str,
                  upload: ResumeUpload, filename: str) -> Tuple[StoredResume, bool]:
    sha256 = hashlib.sha256(upload.data).hexdigest()
    existing = accounts.get_resume(user_id)
    if existing and existing.file_sha256 == sha256 and (
            existing.edited or existing.parsed_by == current_parser_key()):
        logger.info("account_resume user=%s reused=1", user_id)
        return existing, True

    profile = parse_extracted(upload)
    key = new_key(user_id, upload.file_type)
    files.put(key, upload.data)
    try:
        old_key = accounts.save_resume(
            user_id, file_key=key, file_sha256=sha256, file_type=upload.file_type,
            file_size=upload.size, filename=display_filename(filename),
            parsed_by=produced_by(profile), profile=profile,
        )
    except Exception:
        files.delete(key)
        raise
    if old_key:
        try:
            files.delete(old_key)
        except Exception as e:  # the new resume is saved; the old file is only left over
            logger.error("account_resume_old_file_delete_failed user=%s error=%s", user_id,
                         type(e).__name__)
    logger.info("account_resume user=%s reused=0", user_id)
    return accounts.get_resume(user_id), False
