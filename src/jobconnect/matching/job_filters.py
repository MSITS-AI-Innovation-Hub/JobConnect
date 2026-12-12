"""
Filters that hide jobs a person does not qualify for or does not want.

- education: the person's highest education. Jobs that ask for more are hidden, unless they
  accept equivalent experience.
- experience_years: the person's years of work. Jobs that ask for more are hidden.
- job_types: full_time, part_time, internship. Jobs of another kind are hidden.

Most postings do not state these things (about 70% state no degree or years, about half no
schedule). Those jobs are kept, and their cards say so, unless stated_only is set.

What a job asks for is read by requirements.py; the schedule comes from the job feed's type
and, when that is empty, from a labeled line in the description such as "Job Schedule: Full
time". Internships are told by the title ("Intern", "Internship", "Co-op").
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import FrozenSet, Iterable, Optional, Union

from jobconnect.api.schemas import JobFacts, JobPosting
from jobconnect.matching.requirements import (
    DEGREE_LEVELS,
    parse_job_requirements,
    student_text,
)

EDUCATION_LEVELS = {"high_school": 0, "associate": 1, "bachelor": 2, "master": 3,
                    "doctorate": 4}
FULL_TIME, PART_TIME, INTERNSHIP = "full_time", "part_time", "internship"
JOB_TYPES = (FULL_TIME, PART_TIME, INTERNSHIP)
_SCHEDULES = {FULL_TIME, PART_TIME}

_FEED_SCHEDULES = {
    "full-time": frozenset({FULL_TIME}),
    "part-time": frozenset({PART_TIME}),
    "full-or-part-time": frozenset({FULL_TIME, PART_TIME}),
}
_SCHEDULE_WORD = r"(full|part)[- ]?time\b"
# "Job Schedule:** Full time", "Employment Type: **Part-Time**", "Type** _Regular Full-Time_".
# A plain "full-time" in the text is not enough: it is often about pay ("the full-time salary
# range") or school ("full or part-time enrollment").
_LABELED_SCHEDULE_RE = re.compile(
    r"\b(?:job schedule|schedule|job type|employment type|position type|shift type|"
    r"worker type|time type|type|status)\W{0,12}(?:regular\W+)?" + _SCHEDULE_WORD,
    re.IGNORECASE)
# "Part-Time / Full-Time", "Full-time or part-time", or "Full-Time, Part-Time" right after
# the labeled one
_SECOND_SCHEDULE_RE = re.compile(r"\W{0,6}(?:or|and|/|,)\W{0,6}" + _SCHEDULE_WORD,
                                 re.IGNORECASE)
_TITLE_SCHEDULE_RE = re.compile(r"\b" + _SCHEDULE_WORD, re.IGNORECASE)
_INTERNSHIP_RE = re.compile(r"\bintern(?:s|ship|ships)?\b|\bco-?op\b", re.IGNORECASE)


@dataclass(frozen=True)
class JobFilters:
    education: Optional[int] = None  # level 0 (high school) to 4 (doctorate)
    experience_years: Optional[float] = None
    job_types: FrozenSet[str] = frozenset()
    stated_only: bool = False  # also hide jobs that do not state what is filtered on

    def __bool__(self) -> bool:
        return (self.education is not None or self.experience_years is not None
                or bool(self.job_types))

    @classmethod
    def from_params(cls, education: Optional[str] = None,
                    experience_years: Optional[float] = None,
                    job_types: Union[str, Iterable[str], None] = None,
                    stated_only: bool = False) -> "JobFilters":
        """Filters from API values; raises ValueError for an unknown education or job type."""
        level = None
        if education:
            if education not in EDUCATION_LEVELS:
                raise ValueError(f"Unknown education {education!r}; use one of "
                                 + ", ".join(EDUCATION_LEVELS))
            level = EDUCATION_LEVELS[education]
        if isinstance(job_types, str):
            job_types = job_types.split(",")
        types = frozenset(t.strip() for t in (job_types or []) if t and t.strip())
        unknown = types - set(JOB_TYPES)
        if unknown:
            raise ValueError(f"Unknown job type {sorted(unknown)[0]!r}; use one of "
                             + ", ".join(JOB_TYPES))
        return cls(level, experience_years, types, stated_only)


def schedules(job: JobPosting) -> FrozenSet[str]:
    """full_time and/or part_time as the job states it; empty when it does not say."""
    known = _FEED_SCHEDULES.get(job.employment_type or "")
    if known:
        return known
    found = {m.group(1).lower() for m in _TITLE_SCHEDULE_RE.finditer(job.title or "")}
    if not found:
        return _labeled_schedules(job.description or "")
    return frozenset(FULL_TIME if word == "full" else PART_TIME for word in found)


# Cached: browsing with a filter checks every open job's description on each request
@lru_cache(maxsize=20_000)
def _labeled_schedules(text: str) -> FrozenSet[str]:
    found = set()
    match = _LABELED_SCHEDULE_RE.search(text)
    if match:
        found.add(match.group(1).lower())
        second = _SECOND_SCHEDULE_RE.match(text, match.end())
        if second:
            found.add(second.group(1).lower())
    return frozenset(FULL_TIME if word == "full" else PART_TIME for word in found)


def is_internship(job: JobPosting) -> bool:
    return job.employment_type == "internship" or bool(_INTERNSHIP_RE.search(job.title or ""))


def job_facts(job: JobPosting) -> JobFacts:
    """What the job asks for and its schedule, for the card and the filters."""
    requirements = parse_job_requirements(job)
    kinds = schedules(job)
    return JobFacts(
        education=(DEGREE_LEVELS[requirements.min_degree]
                   if requirements.min_degree is not None else None),
        education_strict=requirements.degree_strict,
        experience_years=requirements.min_years,
        student=(student_text(requirements.student_levels)
                 if requirements.student_required else None),
        job_types=[t for t in JOB_TYPES
                   if t in kinds or (t == INTERNSHIP and is_internship(job))],
    )


def keeps(job: JobPosting, filters: JobFilters) -> bool:
    """Whether the job passes the filters (always True without filters)."""
    if not filters:
        return True
    unstated_ok = not filters.stated_only
    if filters.education is not None or filters.experience_years is not None:
        requirements = parse_job_requirements(job)
        if filters.education is not None:
            if requirements.min_degree is None:
                # A posting for current students states its education too
                if not unstated_ok and not requirements.student_required:
                    return False
            elif requirements.min_degree > filters.education and requirements.degree_strict:
                return False
        if filters.experience_years is not None:
            if requirements.min_years is None:
                if not unstated_ok:
                    return False
            elif requirements.min_years > filters.experience_years:
                return False
    if filters.job_types:
        if INTERNSHIP in filters.job_types and is_internship(job):
            return True
        wanted = filters.job_types & _SCHEDULES
        if not wanted:
            return False  # internships only
        kinds = schedules(job)
        return bool(kinds & wanted) if kinds else unstated_ok
    return True
