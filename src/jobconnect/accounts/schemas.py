"""Request and response bodies for sign-in and the /me endpoints."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from jobconnect.api.schemas import CandidateProfile, JobPosting

SavedJobStatus = Literal["saved", "applied", "interviewing", "offer", "not_selected"]
MAX_NOTE_LENGTH = 1000


class GoogleSignInRequest(BaseModel):
    credential: str = Field(..., min_length=10, max_length=4096,
                            description="The Google ID token from Google Identity Services")


class UserInfo(BaseModel):
    id: str
    email: str
    name: Optional[str] = None
    created_at: datetime


class Preferences(BaseModel):
    digest_opt_in: bool = Field(False, description="Send a weekly email of new matching jobs")
    digest_location: Optional[str] = Field(None, max_length=100,
                                           description="City or region text, e.g. 'Jackson'")
    digest_include_remote: bool = True
    digest_remote_only: bool = False


class ResumeInfo(BaseModel):
    filename: str
    file_type: str
    file_size: int
    uploaded_at: datetime
    updated_at: datetime
    edited: bool = Field(description="The user corrected the profile")
    read_by_ai: bool = Field(description="The profile came from the AI resume reader")
    profile: CandidateProfile


class SignInResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserInfo


class MeResponse(BaseModel):
    user: UserInfo
    preferences: Preferences
    resume: Optional[ResumeInfo] = None


class StoredResumeResponse(BaseModel):
    resume: ResumeInfo
    reused: bool = Field(description="Same file as before: the stored profile was kept and the "
                                     "resume was not read again")
    processing_time_ms: float


class SaveJobRequest(BaseModel):
    status: SavedJobStatus = Field("saved", description="Where the user is with this job")
    note: Optional[str] = Field(None, max_length=MAX_NOTE_LENGTH,
                                description="The user's own note, e.g. who they talked to")
    score: Optional[float] = Field(None, ge=0.0, le=1.0,
                                   description="Match score shown when saved; kept from the "
                                               "first save only")


class SavedJob(BaseModel):
    job_id: str
    status: SavedJobStatus
    note: Optional[str] = None
    title: str
    company: Optional[str] = None
    location: Optional[str] = None
    score: Optional[float] = None
    saved_at: datetime
    updated_at: datetime
    job: Optional[JobPosting] = Field(None, description="The posting as it is now; None if it "
                                                        "was removed")


class SavedJobsResponse(BaseModel):
    jobs: List[SavedJob]
