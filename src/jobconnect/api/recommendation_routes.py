"""
API routes for job recommendations, browsing and job details, and service status.

Resumes are processed in memory and never stored. Logs record outcome, sizes, counts,
and timing only, never resume content, filenames, or the parsed profile.
"""

import time
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

from jobconnect.api.routes import UPLOAD_ERROR_RESPONSES, log_event, read_resume_upload
from jobconnect.api.schemas import (
    EDUCATION_PATTERN,
    MAX_PAGE_SIZE,
    MAX_RADIUS_MILES,
    MAX_RESULTS_LIMIT,
    CandidateProfile,
    ErrorResponse,
    JobListItem,
    JobListResponse,
    JobPosting,
    OccupationSummary,
    RecommendationRequest,
    RecommendationResponse,
    StatusResponse,
)
from jobconnect.api.services import Services, get_services
from jobconnect.jobs.browse import browse_jobs
from jobconnect.jobs.models import ACTIVE
from jobconnect.matching.embeddings import count_without_vectors
from jobconnect.matching.job_filters import JobFilters, job_facts, keeps

router = APIRouter()

JOB_TYPES_PATTERN = (r"^(full_time|part_time|internship)"
                     r"(,(full_time|part_time|internship)){0,2}$")
EDUCATION_HELP = ("Your highest education (high_school, associate, bachelor, master, "
                  "doctorate): hide jobs that ask for more")
YEARS_HELP = "Your years of work: hide jobs that ask for more"
JOB_TYPES_HELP = ("Only these kinds of jobs, comma-separated: full_time, part_time, "
                  "internship")
STATED_ONLY_HELP = "Also hide jobs that do not state the education, years, or type filtered on"


def job_filters(education: Optional[str], experience_years: Optional[int],
                job_types, stated_only: bool) -> JobFilters:
    """The filters from validated request values."""
    return JobFilters.from_params(education, experience_years, job_types, stated_only)


def _recommend(
    services: Services,
    profile: CandidateProfile,
    max_results: int,
    location: Optional[str],
    include_remote: bool,
    remote_only: bool,
    radius_miles: Optional[int] = None,
    keywords: Optional[str] = None,
    filters: Optional[JobFilters] = None,
) -> RecommendationResponse:
    occupations = services.matcher.match_profile(profile) if services.matcher else None
    result = services.recommender.recommend(
        profile,
        top_k=max_results,
        location=(location or "").strip() or None,
        include_remote=include_remote,
        remote_only=remote_only,
        occupations=occupations,
        radius_miles=radius_miles,
        keywords=(keywords or "").strip() or None,
        filters=filters,
    )
    if occupations is not None:
        result.occupations = [
            OccupationSummary(code=t.target_code, title=t.target_title, score=round(t.score, 3))
            for t in occupations.targets
        ]
    last_sync = services.repository.last_successful_sync()
    result.data_as_of = last_sync.finished_at if last_sync else None
    return result


@router.post(
    "/recommendations",
    response_model=RecommendationResponse,
    responses=UPLOAD_ERROR_RESPONSES,
    summary="Upload a resume and get ranked jobs",
    tags=["recommendations"],
)
def recommend_for_upload(
    file: UploadFile = File(..., description="Resume as PDF, DOCX, or TXT"),
    max_results: int = Form(5, ge=1, le=MAX_RESULTS_LIMIT),
    location: Optional[str] = Form(None, max_length=100,
                                   description="City or region text, e.g. 'Jackson'"),
    include_remote: bool = Form(True, description="Add remote jobs to location results"),
    remote_only: bool = Form(False),
    radius_miles: Optional[int] = Form(
        None, ge=1, le=MAX_RADIUS_MILES,
        description="Jobs within this many miles of the location (a Mississippi city or ZIP)"),
    q: Optional[str] = Form(None, max_length=100,
                            description="Search words: rank only jobs that mention one"),
    education: Optional[str] = Form(None, pattern=EDUCATION_PATTERN, description=EDUCATION_HELP),
    experience_years: Optional[int] = Form(None, ge=0, le=60, description=YEARS_HELP),
    job_types: Optional[str] = Form(None, pattern=JOB_TYPES_PATTERN, description=JOB_TYPES_HELP),
    stated_only: bool = Form(False, description=STATED_ONLY_HELP),
    services: Services = Depends(get_services),
) -> RecommendationResponse:
    """
    Parse the resume and return the best-matching active jobs, each with its match score,
    the parts of the score, matched and missing skills, requirement checks, and a plain
    explanation. The parsed profile is returned so the user can see what was read.

    The score is a match score, not a hiring likelihood. The file is not stored.
    """
    upload = read_resume_upload(file, event="recommend")
    result = _recommend(services, upload.profile, max_results, location, include_remote,
                        remote_only, radius_miles, q,
                        job_filters(education, experience_years, job_types, stated_only))
    result.profile = upload.profile
    result.processing_time_ms = round((time.perf_counter() - upload.started) * 1000, 1)
    log_event("recommend", "ok", "ranked", upload.file_type, upload.size, upload.started,
              jobs_searched=result.total_jobs_searched, matches=len(result.matches),
              warnings=len(result.warnings))
    return result


@router.post(
    "/recommendations/profile",
    response_model=RecommendationResponse,
    summary="Get ranked jobs for an already parsed profile",
    tags=["recommendations"],
)
def recommend_for_profile(
    request: RecommendationRequest,
    services: Services = Depends(get_services),
) -> RecommendationResponse:
    """
    Same ranking as POST /recommendations, for a profile the client already has, for
    example after the user corrected the skills read from their resume.
    """
    started = time.perf_counter()
    result = _recommend(services, request.profile, request.max_results, request.location,
                        request.include_remote, request.remote_only, request.radius_miles,
                        request.q,
                        job_filters(request.education, request.experience_years,
                                    request.job_types, request.stated_only))
    result.processing_time_ms = round((time.perf_counter() - started) * 1000, 1)
    log_event("recommend_profile", "ok", "ranked", "json", 0, started,
              jobs_searched=result.total_jobs_searched, matches=len(result.matches),
              warnings=len(result.warnings))
    return result


@router.get(
    "/jobs",
    response_model=JobListResponse,
    summary="Browse open jobs without a resume",
    tags=["jobs"],
)
def list_jobs(
    q: Optional[str] = Query(None, max_length=100,
                             description="Words to look for in the title, description, or "
                                         "requirements, e.g. 'nurse'"),
    location: Optional[str] = Query(None, max_length=100,
                                    description="City or ZIP code, e.g. 'Jackson' or '39201'"),
    radius_miles: Optional[int] = Query(
        None, ge=1, le=MAX_RADIUS_MILES,
        description="Jobs within this many miles of the location (a Mississippi city or ZIP)"),
    include_remote: bool = Query(True, description="Add remote jobs to location results"),
    remote_only: bool = Query(False),
    offset: int = Query(0, ge=0, le=10000, description="Jobs to skip (for later pages)"),
    limit: int = Query(20, ge=1, le=MAX_PAGE_SIZE, description="Jobs per page"),
    education: Optional[str] = Query(None, pattern=EDUCATION_PATTERN,
                                     description=EDUCATION_HELP),
    experience_years: Optional[int] = Query(None, ge=0, le=60, description=YEARS_HELP),
    job_types: Optional[str] = Query(None, pattern=JOB_TYPES_PATTERN,
                                     description=JOB_TYPES_HELP),
    stated_only: bool = Query(False, description=STATED_ONLY_HELP),
    services: Services = Depends(get_services),
) -> JobListResponse:
    """
    Open jobs, newest first (jobs with a search word in the title come first), one page at
    a time, with the total for the filters. No resume needed. The search words are not
    logged.
    """
    started = time.perf_counter()
    filters = job_filters(education, experience_years, job_types, stated_only)
    found = browse_jobs(services.repository, keywords=q, location=location,
                        radius_miles=radius_miles, include_remote=include_remote,
                        remote_only=remote_only, offset=offset, limit=limit,
                        keep=(lambda job: keeps(job, filters)) if filters else None)
    last_sync = services.repository.last_successful_sync()
    log_event("browse", "ok", "listed", "query", 0, started, total=found.total,
              returned=len(found.jobs))
    return JobListResponse(
        jobs=[JobListItem(job=job, distance_miles=found.distances.get(job.id),
                          job_facts=job_facts(job))
              for job in found.jobs],
        total=found.total, offset=offset, limit=limit, warnings=found.warnings,
        hidden_by_filters=found.hidden,
        data_as_of=last_sync.finished_at if last_sync else None,
    )


@router.get(
    "/jobs/{job_id}",
    response_model=JobPosting,
    responses={404: {"model": ErrorResponse, "description": "No job with this id"}},
    summary="Get one job posting",
    tags=["jobs"],
)
def get_job(job_id: str, services: Services = Depends(get_services)) -> JobPosting:
    """
    Full details of one job, by the id returned in recommendations (e.g.
    "fixture:MS-RN-006"). Closed jobs are returned too, with their status.
    """
    job = services.repository.get(job_id)
    if job is None:
        raise HTTPException(status_code=404,
                            detail={"code": "job_not_found", "message": "No job with this id."})
    return job


@router.get(
    "/status",
    response_model=StatusResponse,
    summary="Readiness of job data, embeddings, and occupation matching",
    tags=["status"],
)
def get_status(services: Services = Depends(get_services)) -> StatusResponse:
    """Counts and timestamps for checking that the service is ready to recommend."""
    repository = services.repository
    embedder = services.recommender.embedder
    # Counted in the database: this route is public, so it must not load every job
    active = repository.count(status=ACTIVE)
    without_vectors = count_without_vectors(repository, embedder)
    last_sync = repository.last_successful_sync()
    warnings = list(services.startup_warnings)
    if not active:
        warnings.append("No active jobs are loaded. Run: python scripts/sync_jobs.py")
    elif without_vectors:
        warnings.append("Some jobs have no meaning vector. Run: python scripts/sync_jobs.py")
    return StatusResponse(
        jobs_active=active,
        jobs_total=repository.count(),
        jobs_without_vectors=without_vectors,
        data_as_of=last_sync.finished_at if last_sync else None,
        embedding_model=embedder.name,
        occupation_catalog_loaded=services.matcher is not None,
        warnings=warnings,
    )
