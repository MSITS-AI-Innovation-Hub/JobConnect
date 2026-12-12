"""
Job level compared with the resume's work experience.

A posting's level is read from clear words in its title only: internships and
apprenticeships, senior roles ("Senior", "Sr.", "Lead", "Manager", "Supervisor"), and
leadership roles ("Principal", "Director", "Head of", "Staff Engineer"). A title without
such a word has no level, and nothing is adjusted.

The resume's stage comes from its total years of work experience (or only internships and
student roles). When the dates are unknown, nothing is adjusted.

A clear mismatch lowers the match score by a fixed factor, for example a leadership role for
someone early in their career, or an apprenticeship for someone with years of experience.
"""

import re
from dataclasses import dataclass
from typing import Optional

from jobconnect.api.schemas import CandidateProfile, JobPosting
from jobconnect.matching.requirements import resume_years

INTERNSHIP = "internship"
SENIOR = "senior"
LEADERSHIP = "leadership"

EARLY = "early"  # under 2 years, or only internships and student roles
MID = "mid"  # 2 to 5 years
EXPERIENCED = "experienced"  # 5 to 10 years
SEASONED = "seasoned"  # 10 years or more

_INTERNSHIP_RE = re.compile(
    r"\b(?:intern|internship|co-?op|apprentice|apprenticeship|trainee)s?\b", re.IGNORECASE)
_LEADERSHIP_RE = re.compile(
    r"\b(?:principal|director|head of|vice president|vp|chief)\b"
    # "Staff Software Engineer", "Staff AI & Data Engineer", but not "Staff Nurse"
    r"|\bstaff\b(?=.*\b(?:engineer|scientist|developer|architect)\b)",
    re.IGNORECASE)
_SENIOR_RE = re.compile(r"\b(?:senior|sr|lead|manager|supervisor)\b", re.IGNORECASE)
# Resume roles that do not count as professional experience on their own
_STUDENT_ROLE_RE = re.compile(
    r"\b(?:intern|internship|co-?op|student|trainee|(?:research|teaching|graduate) assistant)\b",
    re.IGNORECASE)

# Score factor for each clear mismatch; any other pair keeps the score as it is
FACTORS = {
    (EARLY, LEADERSHIP): 0.6,
    (EARLY, SENIOR): 0.85,
    (MID, LEADERSHIP): 0.85,
    (MID, INTERNSHIP): 0.85,
    (EXPERIENCED, LEADERSHIP): 0.9,
    (EXPERIENCED, INTERNSHIP): 0.75,
    (SEASONED, INTERNSHIP): 0.75,
}

_LEVEL_WORDS = {
    INTERNSHIP: "an internship or apprenticeship",
    SENIOR: "a senior role",
    LEADERSHIP: "a leadership role",
}


@dataclass(frozen=True)
class LevelFit:
    job_level: Optional[str]  # INTERNSHIP, SENIOR, LEADERSHIP, or None
    factor: float  # 1.0 unless the level clearly does not fit
    note: Optional[str]  # a sentence for the explanation when factor < 1


def job_level(title: str) -> Optional[str]:
    """The level a job title states clearly, or None."""
    if _INTERNSHIP_RE.search(title or ""):
        return INTERNSHIP
    if _LEADERSHIP_RE.search(title or ""):
        return LEADERSHIP
    if _SENIOR_RE.search(title or ""):
        return SENIOR
    return None


def career_stage(profile: CandidateProfile) -> Optional[str]:
    """EARLY, MID, EXPERIENCED, or SEASONED from the work history, or None if unknown."""
    titled = [e for e in profile.experience if e.title]
    if titled and all(_STUDENT_ROLE_RE.search(e.title) for e in titled):
        return EARLY
    years = resume_years(profile)
    if years is None:
        return None
    if years < 2:
        return EARLY
    if years < 5:
        return MID
    if years < 10:
        return EXPERIENCED
    return SEASONED


def _years_text(profile: CandidateProfile) -> str:
    years = resume_years(profile)
    if years is None:
        return "internships or student roles"
    if years < 1:
        return "under a year of work experience"
    rounded = round(years)
    return f"about {rounded} year{'s' if rounded != 1 else ''} of work experience"


def level_fit(job: JobPosting, profile: CandidateProfile,
              stage: Optional[str] = None) -> LevelFit:
    """How the job's stated level fits the resume. Pass stage to avoid recomputing it."""
    level = job_level(job.title)
    stage = stage if stage is not None else career_stage(profile)
    factor = FACTORS.get((stage, level), 1.0) if level and stage else 1.0
    note = None
    if factor < 1.0:
        note = (f"The title suggests {_LEVEL_WORDS[level]}, and your resume shows "
                f"{_years_text(profile)}.")
    return LevelFit(job_level=level, factor=factor, note=note)
