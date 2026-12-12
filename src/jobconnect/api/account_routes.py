"""
Sign-in and the signed-in user's own data: profile, stored resume, email preferences,
recommendations from the stored profile, saved jobs, and deleting it all.

Off unless ACCOUNTS_ENABLED is true. Logs record user ids and outcomes only, never email
addresses, names, filenames, or resume content.
"""

import logging
import time
from html import escape
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from jobconnect.accounts.auth import (
    AuthError,
    GoogleUnavailableError,
    issue_token,
    read_token,
    session_secret_ready,
)
from jobconnect.accounts.models import SavedJobRow, UserRow
from jobconnect.accounts.repository import StoredResume, TooManySavedJobsError
from jobconnect.accounts.resumes import is_ai_read, store_upload
from jobconnect.accounts.schemas import (
    GoogleSignInRequest,
    MeResponse,
    Preferences,
    ResumeInfo,
    SavedJob,
    SavedJobsResponse,
    SaveJobRequest,
    SignInResponse,
    StoredResumeResponse,
    UserInfo,
)
from jobconnect.api.recommendation_routes import (
    EDUCATION_HELP,
    EDUCATION_PATTERN,
    JOB_TYPES_HELP,
    JOB_TYPES_PATTERN,
    STATED_ONLY_HELP,
    YEARS_HELP,
    _recommend,
    job_filters,
)
from jobconnect.api.routes import UPLOAD_ERROR_RESPONSES, log_event, read_resume_file
from jobconnect.api.schemas import (
    MAX_RADIUS_MILES,
    MAX_RESULTS_LIMIT,
    ErrorResponse,
    ProfileInput,
    RecommendationResponse,
)
from jobconnect.api.services import Services, get_services
from jobconnect.config import settings

logger = logging.getLogger("jobconnect.accounts")

router = APIRouter(tags=["accounts"])
_bearer = HTTPBearer(auto_error=False)

AUTH_RESPONSES = {401: {"model": ErrorResponse, "description": "Not signed in or session expired"},
                  404: {"model": ErrorResponse, "description": "Accounts are turned off"}}
MEDIA_TYPES = {"pdf": "application/pdf", "txt": "text/plain; charset=utf-8",
               "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def _error(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


def accounts_services(services: Services = Depends(get_services)) -> Services:
    if not settings.accounts_enabled or services.accounts is None:
        _error(404, "accounts_disabled", "Sign-in is not available.")
    return services


def current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    services: Services = Depends(accounts_services),
) -> UserRow:
    if credentials is None:
        _error(401, "not_signed_in", "Please sign in.")
    try:
        user_id = read_token(credentials.credentials)
    except AuthError:
        _error(401, "session_expired", "Your session has expired. Please sign in again.")
    user = services.accounts.get_user(user_id)
    if user is None:
        _error(401, "session_expired", "Your session has expired. Please sign in again.")
    return user


def _user_info(user: UserRow) -> UserInfo:
    return UserInfo(id=user.id, email=user.email, name=user.name, created_at=user.created_at)


def _preferences(user: UserRow) -> Preferences:
    return Preferences(digest_opt_in=user.digest_opt_in, digest_location=user.digest_location,
                       digest_include_remote=user.digest_include_remote,
                       digest_remote_only=user.digest_remote_only)


def _resume_info(resume: StoredResume) -> ResumeInfo:
    return ResumeInfo(filename=resume.filename, file_type=resume.file_type,
                      file_size=resume.file_size, uploaded_at=resume.uploaded_at,
                      updated_at=resume.updated_at, edited=resume.edited,
                      read_by_ai=is_ai_read(resume.parsed_by), profile=resume.profile)


@router.post("/auth/google", response_model=SignInResponse, responses=AUTH_RESPONSES,
             summary="Sign in with a Google ID token")
def sign_in_with_google(request: GoogleSignInRequest,
                        services: Services = Depends(accounts_services)) -> SignInResponse:
    """
    Send the ID token from Google Identity Services. Returns a JobConnect bearer token to put
    in the `Authorization: Bearer ...` header of the /me requests.
    """
    if not session_secret_ready():  # checked first, so no account is made for a failed sign-in
        logger.error("sign_in status=error reason=session_secret_not_set")
        _error(503, "sign_in_unavailable", "Sign-in is not available right now.")
    try:
        identity = services.google_verifier(request.credential)
        user = services.accounts.sign_in(identity.sub, identity.email, identity.name)
        token, expires = issue_token(user.id)
    except AuthError:
        logger.info("sign_in status=error")
        _error(401, "google_sign_in_failed", "Google sign-in could not be verified.")
    except GoogleUnavailableError:
        logger.warning("sign_in status=error reason=google_unreachable")
        _error(503, "google_unavailable", "Google sign-in is not reachable. Please try again.")
    logger.info("sign_in status=ok user=%s", user.id)
    return SignInResponse(access_token=token, expires_at=expires, user=_user_info(user))


@router.get("/me", response_model=MeResponse, responses=AUTH_RESPONSES,
            summary="The signed-in user, their preferences, and stored resume")
def get_me(user: UserRow = Depends(current_user),
           services: Services = Depends(accounts_services)) -> MeResponse:
    resume = services.accounts.get_resume(user.id)
    return MeResponse(user=_user_info(user), preferences=_preferences(user),
                      resume=_resume_info(resume) if resume else None)


@router.put("/me/preferences", response_model=Preferences, responses=AUTH_RESPONSES,
            summary="Update weekly email preferences")
def update_preferences(preferences: Preferences, user: UserRow = Depends(current_user),
                       services: Services = Depends(accounts_services)) -> Preferences:
    location = (preferences.digest_location or "").strip() or None
    updated = services.accounts.update_preferences(
        user.id, **{**preferences.model_dump(), "digest_location": location})
    if updated is None:  # the account was deleted after this request was checked
        _error(401, "session_expired", "Please sign in again.")
    return _preferences(updated)


@router.put("/me/resume", response_model=StoredResumeResponse,
            responses={**AUTH_RESPONSES, **UPLOAD_ERROR_RESPONSES},
            summary="Upload and keep a resume (replaces the stored one)")
def upload_my_resume(
    file: UploadFile = File(..., description="Resume as PDF, DOCX, or TXT"),
    user: UserRow = Depends(current_user),
    services: Services = Depends(accounts_services),
) -> StoredResumeResponse:
    """
    The file and the profile read from it are kept until replaced or deleted. Uploading the
    same file again keeps the stored profile (and any corrections) without reading it again.
    """
    upload = read_resume_file(file, event="account_resume")
    try:
        resume, reused = store_upload(services.accounts, services.file_store, user.id, upload,
                                      file.filename or "")
    except LookupError:  # the account was deleted while the resume was being read
        _error(401, "session_expired", "Please sign in again.")
    log_event("account_resume", "ok", "reused" if reused else "stored", upload.file_type,
              upload.size, upload.started)
    return StoredResumeResponse(
        resume=_resume_info(resume), reused=reused,
        processing_time_ms=round((time.perf_counter() - upload.started) * 1000, 1))


@router.put("/me/profile", response_model=ResumeInfo, responses=AUTH_RESPONSES,
            summary="Save corrections to the stored profile")
def update_my_profile(profile: ProfileInput, user: UserRow = Depends(current_user),
                      services: Services = Depends(accounts_services)) -> ResumeInfo:
    resume = services.accounts.update_profile(user.id, profile)
    if resume is None:
        _error(404, "no_resume", "Upload a resume first.")
    return _resume_info(resume)


@router.get("/me/resume/file", responses=AUTH_RESPONSES, summary="Download the stored resume")
def download_my_resume(user: UserRow = Depends(current_user),
                       services: Services = Depends(accounts_services)) -> Response:
    resume = services.accounts.get_resume(user.id)
    if resume is None:
        _error(404, "no_resume", "No resume is stored.")
    try:
        data = services.file_store.get(resume.file_key)
    except Exception as e:  # missing from the folder or bucket
        logger.error("account_resume_file_missing user=%s error=%s", user.id, type(e).__name__)
        _error(404, "resume_file_missing",
               "The stored file could not be found. Please upload the resume again.")
    return Response(content=data, media_type=MEDIA_TYPES.get(resume.file_type),
                    headers={"Content-Disposition": content_disposition(resume.filename,
                                                                        resume.file_type),
                             "Cache-Control": "no-store"})


def content_disposition(filename: str, file_type: str) -> str:
    """Download header that works for any name: an ASCII fallback plus the UTF-8 name."""
    ascii_name = filename.encode("ascii", "ignore").decode().strip()
    if not ascii_name or ascii_name.startswith("."):
        ascii_name = f"resume.{file_type}"
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename)}'


@router.delete("/me/resume", status_code=204, responses=AUTH_RESPONSES,
               summary="Delete the stored resume and profile")
def delete_my_resume(user: UserRow = Depends(current_user),
                     services: Services = Depends(accounts_services)) -> Response:
    resume = services.accounts.get_resume(user.id)
    if resume:
        # The file goes first: if that fails, the request fails and can be retried, instead
        # of leaving a file that nothing points to
        services.file_store.delete(resume.file_key)
        services.accounts.delete_resume(user.id, file_key=resume.file_key)
    logger.info("account_resume_deleted user=%s", user.id)
    return Response(status_code=204)


@router.get("/me/recommendations", response_model=RecommendationResponse,
            responses=AUTH_RESPONSES, summary="Ranked jobs for the stored profile")
def my_recommendations(
    max_results: int = Query(5, ge=1, le=MAX_RESULTS_LIMIT),
    location: Optional[str] = Query(None, max_length=100,
                                    description="Defaults to the saved email location"),
    include_remote: Optional[bool] = Query(None),
    remote_only: Optional[bool] = Query(None),
    radius_miles: Optional[int] = Query(None, ge=1, le=MAX_RADIUS_MILES),
    q: Optional[str] = Query(None, max_length=100,
                             description="Search words: rank only jobs that mention one"),
    education: Optional[str] = Query(None, pattern=EDUCATION_PATTERN,
                                     description=EDUCATION_HELP),
    experience_years: Optional[int] = Query(None, ge=0, le=60, description=YEARS_HELP),
    job_types: Optional[str] = Query(None, pattern=JOB_TYPES_PATTERN,
                                     description=JOB_TYPES_HELP),
    stated_only: bool = Query(False, description=STATED_ONLY_HELP),
    user: UserRow = Depends(current_user),
    services: Services = Depends(accounts_services),
) -> RecommendationResponse:
    """Same ranking as POST /recommendations, from the stored profile. No resume is read."""
    started = time.perf_counter()
    resume = services.accounts.get_resume(user.id)
    if resume is None:
        _error(404, "no_resume", "Upload a resume first.")
    result = _recommend(
        services, resume.profile, max_results,
        location if location is not None else user.digest_location,
        user.digest_include_remote if include_remote is None else include_remote,
        user.digest_remote_only if remote_only is None else remote_only,
        radius_miles,
        q,
        job_filters(education, experience_years, job_types, stated_only),
    )
    result.profile = resume.profile
    result.processing_time_ms = round((time.perf_counter() - started) * 1000, 1)
    return result


def _saved_job(row: SavedJobRow, posting) -> SavedJob:
    return SavedJob(job_id=row.job_id, status=row.status, note=row.note, title=row.title,
                    company=row.company, location=row.location, score=row.score,
                    saved_at=row.saved_at, updated_at=row.updated_at, job=posting)


@router.get("/me/saved-jobs", response_model=SavedJobsResponse, responses=AUTH_RESPONSES,
            summary="Jobs the user saved, with where they are with each")
def list_saved_jobs(user: UserRow = Depends(current_user),
                    services: Services = Depends(accounts_services)) -> SavedJobsResponse:
    rows = services.accounts.saved_jobs(user.id)
    return SavedJobsResponse(jobs=[_saved_job(row, services.repository.get(row.job_id))
                                   for row in rows])


@router.put("/me/saved-jobs/{job_id}", response_model=SavedJob,
            responses={**AUTH_RESPONSES,
                       409: {"model": ErrorResponse, "description": "Too many saved jobs"}},
            summary="Save a job, or change its status or note")
def save_job(job_id: str, request: SaveJobRequest, user: UserRow = Depends(current_user),
             services: Services = Depends(accounts_services)) -> SavedJob:
    """
    The status is the user's own record of where they are (JobConnect does not apply for
    them). Saving a job that is already saved updates its status and note.
    """
    posting = services.repository.get(job_id)
    # A job removed from the job data can still be updated once saved (its copy is kept)
    saved = None if posting else services.accounts.saved_job(user.id, job_id)
    if posting is None and saved is None:
        _error(404, "job_not_found", "No job with this id.")
    source = posting or saved
    note = (request.note or "").strip() or None
    try:
        row = services.accounts.save_job(
            user.id, job_id, status=request.status, note=note, title=source.title,
            company=source.company, location=source.location, score=request.score)
    except LookupError:
        _error(401, "session_expired", "Please sign in again.")
    except TooManySavedJobsError:
        _error(409, "too_many_saved_jobs",
               "You have saved the most jobs allowed. Remove some to save more.")
    logger.info("saved_job status=%s user=%s", request.status, user.id)
    return _saved_job(row, posting)


@router.delete("/me/saved-jobs/{job_id}", status_code=204, responses=AUTH_RESPONSES,
               summary="Remove a saved job")
def unsave_job(job_id: str, user: UserRow = Depends(current_user),
               services: Services = Depends(accounts_services)) -> Response:
    services.accounts.unsave_job(user.id, job_id)
    return Response(status_code=204)


@router.delete("/me", status_code=204, responses=AUTH_RESPONSES,
               summary="Delete the account and everything stored about it")
def delete_me(user: UserRow = Depends(current_user),
              services: Services = Depends(accounts_services)) -> Response:
    # Files first, so a failure leaves the account in place to retry; then once more after
    # the records are gone, for a file an upload in progress saved meanwhile
    services.file_store.delete_user_files(user.id)
    services.accounts.delete_user(user.id)
    try:
        services.file_store.delete_user_files(user.id)
    except Exception as e:
        logger.error("account_files_delete_failed user=%s error=%s", user.id, type(e).__name__)
    logger.info("account_deleted user=%s", user.id)
    return Response(status_code=204)


def _page(body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html><head><meta charset='utf-8'><title>JobConnect</title>"
        "<meta name='viewport' content='width=device-width'></head>"
        "<body style='font-family:sans-serif;max-width:520px;margin:48px auto;padding:0 16px'>"
        f"<h1 style='font-size:20px'>JobConnect</h1>{body}</body></html>",
        status_code=status_code)


@router.get("/unsubscribe", response_class=HTMLResponse, include_in_schema=False)
def unsubscribe_confirm(token: str = Query(..., min_length=10, max_length=100),
                        services: Services = Depends(accounts_services)) -> HTMLResponse:
    """
    The link in every weekly email opens a confirm button. Opening the link changes nothing,
    because mail security scanners follow links and would unsubscribe people silently.
    """
    action = escape(f"unsubscribe?token={quote(token)}", quote=True)
    return _page(
        "<p>Stop getting weekly job emails from JobConnect?</p>"
        f"<form method='post' action='{action}'>"
        "<button type='submit' style='padding:10px 18px;font-size:15px'>Unsubscribe</button>"
        "</form>")


@router.post("/unsubscribe", response_class=HTMLResponse, include_in_schema=False)
def unsubscribe(token: str = Query(..., min_length=10, max_length=100),
                services: Services = Depends(accounts_services)) -> HTMLResponse:
    """The confirm button, and mail apps' one-click unsubscribe (List-Unsubscribe-Post)."""
    if services.accounts.unsubscribe(token):
        return _page("<p>You will no longer get weekly job emails from JobConnect. You can turn "
                     "them back on in your account settings.</p>")
    return _page("<p>This unsubscribe link is not valid. It may belong to a deleted "
                 "account.</p>", status_code=404)
