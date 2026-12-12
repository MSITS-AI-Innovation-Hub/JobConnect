"""
Browse open jobs without a resume: newest first, with optional keyword, place, and distance.

Each call returns one page. Without a distance it is sorted, paged, and counted in the
database. With a distance it reads only each job's id, location, and remote flag, keeps the
jobs in range, and then loads the full postings for the one page shown. With a filter on
what jobs ask for (education, years, job type), which is read from the posting text, it
loads every posting for the search and keeps those that pass.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from jobconnect.api.schemas import JobPosting
from jobconnect.jobs.places import resolve_area
from jobconnect.jobs.repository import JobRepository


@dataclass
class JobPage:
    jobs: List[JobPosting]
    total: int
    distances: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    hidden: int = 0  # jobs left out by the keep filter


def browse_jobs(
    repository: JobRepository,
    keywords: Optional[str] = None,
    location: Optional[str] = None,
    radius_miles: Optional[int] = None,
    include_remote: bool = True,
    remote_only: bool = False,
    offset: int = 0,
    limit: int = 20,
    keep: Optional[Callable[[JobPosting], bool]] = None,
) -> JobPage:
    """One page of open jobs for the filters, and how many match in all."""
    warnings: List[str] = []
    area = resolve_area(location, radius_miles, remote_only, warnings)
    if keep is not None:
        return _kept_page(repository, area, keywords, include_remote, remote_only, offset,
                          limit, keep, warnings)
    if area.center is None:
        jobs, total = repository.page(keywords, location=area.location,
                                      include_remote=include_remote, remote_only=remote_only,
                                      offset=offset, limit=limit)
        return JobPage(jobs, total, warnings=warnings)

    kept: List[str] = []
    distances: Dict[str, float] = {}
    for job_id, job_location, remote_type in repository.locations(keywords):
        if remote_type == "remote":
            if include_remote:
                kept.append(job_id)
            continue
        miles = area.miles_to(job_location)
        if miles is not None and miles <= area.radius_miles:
            kept.append(job_id)
            distances[job_id] = round(miles, 1)
    shown = kept[offset:offset + limit]
    return JobPage(
        repository.get_many(shown), len(kept),
        {job_id: distances[job_id] for job_id in shown if job_id in distances}, warnings,
    )


def jobs_in_area(repository: JobRepository, area, keywords=None, include_remote: bool = True,
                 remote_only: bool = False):
    """
    Every open job for the search in browse order, and each nearby job's distance in miles.
    With a map point (see places.resolve_area) jobs are kept by distance; otherwise by the
    place name in the job's location.
    """
    if area.center is None:
        return repository.search(keywords, location=area.location,
                                 include_remote=include_remote, remote_only=remote_only,
                                 limit=None), {}
    jobs: List[JobPosting] = []
    distances: Dict[str, float] = {}
    for job in repository.search(keywords, limit=None):
        if job.remote_type == "remote":
            if include_remote:
                jobs.append(job)
            continue
        miles = area.miles_to(job.location)
        if miles is not None and miles <= area.radius_miles:
            jobs.append(job)
            distances[job.id] = round(miles, 1)
    return jobs, distances


def _kept_page(repository, area, keywords, include_remote, remote_only, offset, limit, keep,
               warnings) -> JobPage:
    """A page of the jobs that pass keep, from every posting for the search, in browse order."""
    jobs, distances = jobs_in_area(repository, area, keywords, include_remote, remote_only)
    kept = [job for job in jobs if keep(job)]
    shown = kept[offset:offset + limit]
    return JobPage(
        shown, len(kept),
        {job.id: distances[job.id] for job in shown if job.id in distances}, warnings,
        hidden=len(jobs) - len(kept),
    )
