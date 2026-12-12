"""
Pydantic schemas for API requests and responses.
"""

from datetime import datetime, timezone
from typing import Annotated, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, Field


class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "healthy"
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    version: str = "0.1.0"


class Education(BaseModel):
    """Education record."""

    degree: Optional[str] = None
    field: Optional[str] = None
    institution: Optional[str] = None
    year: Optional[int] = None
    in_progress: bool = Field(
        default=False,
        description="True when the resume says the degree is not finished yet, e.g. "
                    "\"Expected May 2028\"; year is then the expected year")


class Experience(BaseModel):
    """Work experience record."""

    title: Optional[str] = None
    company: Optional[str] = None
    years: Optional[float] = None
    description: Optional[str] = None


class CandidateProfile(BaseModel):
    """Structured candidate profile extracted from resume."""

    skills: List[str] = Field(default_factory=list)
    education: List[Education] = Field(default_factory=list)
    experience: List[Experience] = Field(default_factory=list)
    certifications: List[str] = Field(default_factory=list)
    location: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)


# Limits on a profile sent by a client (an edited profile, or one to rank). Parsers never come
# near them; they stop a huge request from slowing ranking or inflating a Bedrock call.
PROFILE_LIMITS = {"skills": 500, "certifications": 200, "education": 50, "experience": 100,
                  "warnings": 50}
MAX_PROFILE_TEXT = 300
MAX_EXPERIENCE_DESCRIPTION = 5_000
MAX_EXPERIENCE_YEARS = 80


def check_profile_size(profile: CandidateProfile) -> CandidateProfile:
    """Reject a client-sent profile with too many entries, overlong text, or odd years."""
    for name, limit in PROFILE_LIMITS.items():
        if len(getattr(profile, name)) > limit:
            raise ValueError(f"{name} has more than {limit} entries")
    texts = [*profile.skills, *profile.certifications, *profile.warnings, profile.location]
    for school in profile.education:
        texts += [school.degree, school.field, school.institution]
    for job in profile.experience:
        texts += [job.title, job.company]
        if job.description and len(job.description) > MAX_EXPERIENCE_DESCRIPTION:
            raise ValueError(f"an experience description is over "
                             f"{MAX_EXPERIENCE_DESCRIPTION} characters")
        if job.years is not None and not 0 <= job.years <= MAX_EXPERIENCE_YEARS:
            raise ValueError(f"experience years must be between 0 and {MAX_EXPERIENCE_YEARS}")
    if any(text and len(text) > MAX_PROFILE_TEXT for text in texts):
        raise ValueError(f"a profile entry is over {MAX_PROFILE_TEXT} characters")
    return profile


def trim_to_limits(profile: CandidateProfile) -> CandidateProfile:
    """
    Cut a parsed profile to the limits above, so a profile the API returned is always
    accepted when the frontend sends it back (even for an unusual or adversarial resume).
    """
    def cut(text: Optional[str]) -> Optional[str]:
        return text[:MAX_PROFILE_TEXT] if text else text

    for name, limit in PROFILE_LIMITS.items():
        setattr(profile, name, [cut(item) if isinstance(item, str) else item
                                for item in getattr(profile, name)[:limit]])
    profile.location = cut(profile.location)
    for school in profile.education:
        school.degree, school.field = cut(school.degree), cut(school.field)
        school.institution = cut(school.institution)
    for job in profile.experience:
        job.title, job.company = cut(job.title), cut(job.company)
        if job.description:
            job.description = job.description[:MAX_EXPERIENCE_DESCRIPTION]
        if job.years is not None and not 0 <= job.years <= MAX_EXPERIENCE_YEARS:
            job.years = None
    return profile


# A profile in a request body (see check_profile_size)
ProfileInput = Annotated[CandidateProfile, AfterValidator(check_profile_size)]


class ErrorDetail(BaseModel):
    """Machine-readable error code plus a message suitable for showing to users."""

    code: str
    message: str


class ErrorResponse(BaseModel):
    """Error body returned by API endpoints."""

    detail: ErrorDetail


class ResumeParseResponse(BaseModel):
    """Response from resume parsing endpoint."""

    profile: CandidateProfile
    extracted_text_length: int
    processing_time_ms: float


class JobPosting(BaseModel):
    """Job posting details. Optional fields are None when the source does not provide them."""

    id: str
    title: str
    company: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    requirements: Optional[str] = None
    apply_url: Optional[str] = None
    posted_at: Optional[datetime] = None
    source: str = "fixture"
    soc_code: Optional[str] = None
    employment_type: Optional[str] = None
    remote_type: Optional[str] = None
    status: str = "active"
    last_seen_at: Optional[datetime] = None
    is_synthetic: bool = False


class RequirementCheck(BaseModel):
    """One hard requirement of a job compared with the resume."""

    kind: str  # "degree", "experience", "credential", or "enrollment" (a current student)
    name: str
    status: str  # "met", "not_met", or "not_found" (not mentioned in the resume)
    detail: str
    score: float = Field(ge=0.0, le=1.0)


class OtherOpening(BaseModel):
    """Another posting of the same job (same employer and title) at another place."""

    id: str
    title: str
    location: Optional[str] = None
    apply_url: Optional[str] = None
    distance_miles: Optional[float] = None


class JobFacts(BaseModel):
    """What a job asks for and its schedule, as read from the posting. None when not stated."""

    education: Optional[str] = Field(
        default=None, description="Lowest degree asked for, e.g. \"bachelor's degree\"")
    education_strict: bool = Field(
        default=True, description="False when equivalent experience is accepted instead")
    experience_years: Optional[float] = Field(default=None, description="Years asked for")
    student: Optional[str] = Field(
        default=None, description="Set when only current students may apply, e.g. "
                                  "\"current master's or PhD student\"")
    job_types: List[str] = Field(
        default_factory=list,
        description="full_time, part_time, internship; empty when the posting does not say")


JobType = Literal["full_time", "part_time", "internship"]
EDUCATION_PATTERN = r"^(high_school|associate|bachelor|master|doctorate)$"


class JobMatch(BaseModel):
    """
    A ranked job with its match score, the parts of the score, and the evidence behind it.

    A component is None when there was nothing to compare (for example, a posting that
    lists no skills). For ranking, a job with no readable skills counts as a neutral skill
    match, and a skill share built on few skills counts as weak evidence.
    """

    job: JobPosting
    score: float = Field(ge=0.0, le=1.0)
    semantic_similarity: Optional[float] = None
    skill_match: Optional[float] = None
    requirements_match: Optional[float] = None
    occupation_fit: Optional[float] = None
    title_match: Optional[float] = Field(
        default=None, ge=0.0, le=1.0,
        description="How close the posting title is to the resume's job titles (shared words "
                    "weighted by rarity); None when the resume has no job titles")
    job_level: Optional[str] = Field(
        default=None, description="Level the job title states: 'internship', 'senior', or "
                                  "'leadership'; None when the title states none")
    level_fit: float = Field(
        default=1.0, ge=0.0, le=1.0,
        description="Factor applied to the score: below 1 when the job's level clearly does "
                    "not fit the resume's work experience")
    matched_skills: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    missing_preferred_skills: List[str] = Field(default_factory=list)
    requirement_checks: List[RequirementCheck] = Field(default_factory=list)
    missing_requirements: List[str] = Field(default_factory=list)
    explanation: str
    distance_miles: Optional[float] = Field(
        default=None, description="Straight-line miles from the searched place (distance "
                                  "searches only; None for remote jobs or unknown places)"
    )
    other_openings: List[OtherOpening] = Field(
        default_factory=list,
        description="Lower-ranked postings of the same job (same employer and title) at other "
                    "places, shown with this one instead of as separate results (at most 25)")
    other_openings_count: int = Field(
        default=0, ge=0, description="How many other postings of the same job there are in all")
    job_facts: Optional[JobFacts] = None


MAX_RESULTS_LIMIT = 50
MAX_RADIUS_MILES = 200


class RecommendationRequest(BaseModel):
    """Recommendations for a profile the client already has (for example, one the user edited)."""

    profile: ProfileInput
    max_results: int = Field(default=5, ge=1, le=MAX_RESULTS_LIMIT)
    location: Optional[str] = Field(
        default=None, max_length=100, description="City or region text, e.g. 'Jackson'"
    )
    include_remote: bool = Field(default=True, description="Add remote jobs to location results")
    remote_only: bool = False
    q: Optional[str] = Field(
        default=None, max_length=100,
        description="Search words: rank only jobs with one in the title, description, or "
                    "requirements, e.g. 'nurse'")
    radius_miles: Optional[int] = Field(
        default=None, ge=1, le=MAX_RADIUS_MILES,
        description="Jobs within this many miles of the location (a Mississippi city or ZIP)",
    )
    education: Optional[str] = Field(
        default=None, pattern=EDUCATION_PATTERN,
        description="Your highest education: hide jobs that ask for more")
    experience_years: Optional[int] = Field(
        default=None, ge=0, le=60,
        description="Your years of work: hide jobs that ask for more")
    job_types: List[JobType] = Field(
        default_factory=list, max_length=3,
        description="Only these kinds of jobs: full_time, part_time, internship")
    stated_only: bool = Field(
        default=False,
        description="Also hide jobs that do not state the education, years, or type filtered on")


class OccupationSummary(BaseModel):
    """A matched O*NET occupation (.00 code) for the resume."""

    code: str
    title: str
    score: float


class RecommendationResponse(BaseModel):
    """Ranked jobs for a resume, with the evidence behind each one."""

    matches: List[JobMatch]
    total_jobs_searched: int
    processing_time_ms: float
    notice: str = ""
    warnings: List[str] = Field(default_factory=list)
    ranker_version: str = ""
    embedding_model: str = ""
    profile: Optional[CandidateProfile] = Field(
        default=None, description="What was read from the resume (upload endpoint only)"
    )
    hidden_by_filters: int = Field(
        default=0, ge=0, description="Open jobs left out by the education, years, and type "
                                     "filters")
    resume_education: Optional[str] = Field(
        default=None, pattern=EDUCATION_PATTERN,
        description="Highest education the resume shows, for filling in the filter")
    resume_years: Optional[float] = Field(
        default=None, description="Years of work the resume shows, for filling in the filter")
    resume_studying: Optional[str] = Field(
        default=None, pattern=EDUCATION_PATTERN,
        description="A degree the resume shows still in progress (resume_education is then "
                    "the level finished before it)")
    resume_studying_year: Optional[int] = Field(
        default=None, description="When the degree in progress is expected, if stated")
    occupations: List[OccupationSummary] = Field(default_factory=list)
    data_as_of: Optional[datetime] = Field(
        default=None, description="When the job data was last synced successfully"
    )


MAX_PAGE_SIZE = 50


class JobListItem(BaseModel):
    """A job in a browse list, with its distance when the search used one."""

    job: JobPosting
    distance_miles: Optional[float] = Field(
        default=None, description="Straight-line miles from the searched place, if any"
    )
    job_facts: Optional[JobFacts] = None


class JobListResponse(BaseModel):
    """One page of open jobs, newest first, for browsing without a resume."""

    jobs: List[JobListItem]
    total: int = Field(description="Open jobs matching the filters, on all pages")
    hidden_by_filters: int = Field(
        default=0, ge=0, description="Open jobs left out by the education, years, and type "
                                     "filters")
    offset: int
    limit: int
    warnings: List[str] = Field(default_factory=list)
    data_as_of: Optional[datetime] = Field(
        default=None, description="When the job data was last synced successfully"
    )


class StatusResponse(BaseModel):
    """Readiness of the job data, embeddings, and occupation catalog."""

    jobs_active: int
    jobs_total: int
    jobs_without_vectors: int
    data_as_of: Optional[datetime] = None
    embedding_model: str
    occupation_catalog_loaded: bool
    warnings: List[str] = Field(default_factory=list)
