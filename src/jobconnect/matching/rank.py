"""
Rank stored jobs for a resume profile.

Score (a match score, not a hiring likelihood) is a weighted average of components on a
0-1 scale, times a job-level factor:

- semantic: embedding similarity between the resume summary and the posting text
- skills: share of the posting's skills found in the resume (required count double), pulled
  toward a neutral 0.5 when there are few skills, and 0.5 when the posting lists none (see
  requirements.SKILL_PRIOR), so meaning alone cannot carry a posting to the top
- requirements: average of degree, experience, and license checks (read from the requirements,
  or from the description when the requirements state none), pulled toward a neutral 0.5
  when there are few checks (see requirements.REQUIREMENTS_PRIOR)
- occupation: score of a matched O*NET occupation whose SOC group equals the job's SOC
  group. It only lifts those jobs: for any other job it is left out of the score, not 0.
  Named as evidence, except catch-all "All Other" groups
- title: how close the posting title is to the resume's job titles, by shared words weighted
  by rarity (see title_match.py); left out when the resume has no job titles
- level factor: below 1 when the job title's level clearly does not fit the resume's work
  experience (see level.py), and 0.75 for a posting only for students at another level
  (a graduate internship for a bachelor's student)

The weights (semantic 0.5, skills 0.3, requirements 0.2, occupation 0.2, title 0.1) are the
specification's starting heuristic plus an occupation part chosen on graded matches for six
sample resumes (docs/RANKING_EVAL.md), not a validated model. When a part is unknown or does
not apply (no stated requirements, a job outside the resume's occupations), it is left out
and the remaining weights are renormalized.
"""

import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from jobconnect.api.schemas import (
    CandidateProfile,
    JobMatch,
    OtherOpening,
    RecommendationResponse,
)
from jobconnect.jobs.browse import jobs_in_area
from jobconnect.jobs.places import DEFAULT_ZIP_RADIUS_MILES, resolve_area  # noqa: F401
from jobconnect.jobs.repository import JobRepository
from jobconnect.matching.duplicates import same_job_key
from jobconnect.matching.embeddings import (
    Embedder,
    EmbeddingModelNotFoundError,
    load_job_vectors,
    profile_text,
    refresh_job_embeddings,
)
from jobconnect.matching.explain import NOTICE, explain, missing_requirements
from jobconnect.matching.job_filters import EDUCATION_LEVELS, JobFilters, job_facts, keeps
from jobconnect.matching.level import career_stage, level_fit
from jobconnect.matching.requirements import (
    check_requirements,
    compare_skills,
    degree_level,
    parse_job_requirements,
    requirements_rank_score,
    requirements_score,
    resume_degree_level,
    resume_studying,
    resume_years,
)
from jobconnect.matching.title_match import TitleMatcher
from jobconnect.occupations.models import OccupationMatchResult

RANKER_VERSION = "heuristic-v3"

# Resume vectors kept in memory, by summary text: changing a filter or re-ranking an edited
# profile does not call the embedding service again
PROFILE_VECTOR_CACHE_SIZE = 256
# After the embedding service fails, rank without it for this long instead of making every
# request wait for the same timeout (access errors last longer than a passing outage)
EMBED_PAUSE_SECONDS = 60
EMBED_SETUP_PAUSE_SECONDS = 300
MEANING_UNAVAILABLE = ("The meaning score is unavailable right now, so jobs were ranked on "
                       "skills and requirements only.")

logger = logging.getLogger("jobconnect.matching")


@dataclass(frozen=True)
class RankerWeights:
    semantic: float = 0.5
    skills: float = 0.3
    requirements: float = 0.2
    occupation: float = 0.2
    title: float = 0.1


def combine(components: Dict[str, Optional[float]], weights: RankerWeights) -> float:
    """Weighted average over the components that are known and have weight."""
    used = [(getattr(weights, name, 0), value) for name, value in components.items()
            if value is not None and getattr(weights, name, 0) > 0]
    total = sum(weight for weight, _ in used)
    if total == 0:
        return 0.0
    return round(sum(weight * value for weight, value in used) / total, 3)


# Postings of the same job listed with a result (the rest are not shown)
MAX_OTHER_OPENINGS = 25
# Score factor for a posting only for students at another level (like an experienced
# person's factor for an internship in level.py)
STUDENT_MISMATCH_FACTOR = 0.75
_EDUCATION_NAMES = {level: name for name, level in EDUCATION_LEVELS.items()}

def _nearest_first(others, distances):
    """Other postings of a job, nearest first when the search had a place, else by score."""
    jobs = [item[1] for item in others]
    if not any(distances.get(job.id) is not None for job in jobs):
        return jobs
    def miles(job):
        value = distances.get(job.id)
        return (value is None, value if value is not None else 0.0)

    return sorted(jobs, key=miles)


# A title match at least this close is named in the explanation ("Registered Nurse" and
# "RN Emergency Room" share only "nurse"-like words; "Data Analyst" and "Data Analyst II" are 1.0)
TITLE_NOTE_MIN = 0.5


def title_note(title) -> Optional[str]:
    if title is None or title.resume_title is None or title.score < TITLE_NOTE_MIN:
        return None
    return f"The job title is close to a role in your resume, {title.resume_title}."


class JobRecommender:
    """
    Ranks the active jobs in a repository for a profile.

    With refresh_missing=True (scripts), missing job vectors are computed before ranking.
    The API passes False so a request never embeds every job; job vectors come from
    scripts/sync_jobs.py and a job without one is ranked without the meaning score.
    """

    def __init__(
        self,
        repository: JobRepository,
        embedder: Embedder,
        weights: RankerWeights = RankerWeights(),
        refresh_missing: bool = True,
    ):
        self.repository = repository
        self.embedder = embedder
        self.weights = weights
        self.refresh_missing = refresh_missing
        self._vectors: "OrderedDict[str, object]" = OrderedDict()
        self._lock = threading.Lock()
        self._paused_until = 0.0  # time.monotonic() value

    def _embed_profile(self, summary: str, warnings: list):
        """The resume vector, or None with a warning if the embedding service fails."""
        with self._lock:
            vector = self._vectors.get(summary)
            if vector is not None:
                self._vectors.move_to_end(summary)
                return vector
            paused = time.monotonic() < self._paused_until
        if paused:
            warnings.append(MEANING_UNAVAILABLE)
            return None
        try:
            vector = self.embedder.embed_query([summary])[0]
        except Exception as e:  # missing model, expired key, throttling, network
            pause = (EMBED_SETUP_PAUSE_SECONDS if isinstance(e, EmbeddingModelNotFoundError)
                     else EMBED_PAUSE_SECONDS)
            with self._lock:
                self._paused_until = time.monotonic() + pause
            logger.warning("profile_embedding_failed model=%s error=%s pause_s=%d",
                           self.embedder.name, type(e).__name__, pause)
            warnings.append(MEANING_UNAVAILABLE)
            return None
        with self._lock:
            self._vectors[summary] = vector
            if len(self._vectors) > PROFILE_VECTOR_CACHE_SIZE:
                self._vectors.popitem(last=False)
        return vector

    def _jobs_in_area(self, location, include_remote, remote_only, radius_miles, warnings,
                      keywords=None):
        """
        Active jobs for the filters, and each nearby job's distance in miles. With a radius
        and a Mississippi city or ZIP code, jobs are kept by distance; otherwise (or if the
        place is not on the map) by the place name in the job's location.
        """
        area = resolve_area(location, radius_miles, remote_only, warnings)
        return jobs_in_area(self.repository, area, keywords, include_remote, remote_only)

    def recommend(
        self,
        profile: CandidateProfile,
        top_k: int = 10,
        location: Optional[str] = None,
        include_remote: bool = True,
        remote_only: bool = False,
        occupations: Optional[OccupationMatchResult] = None,
        radius_miles: Optional[int] = None,
        keywords: Optional[str] = None,
        filters: Optional[JobFilters] = None,
    ) -> RecommendationResponse:
        """
        The top_k best jobs for the profile among the open jobs that match the filters.
        keywords (search words) keeps only jobs with a word in the title, description, or
        requirements; filters (education, years, job type, see job_filters.py) hide jobs the
        person does not qualify for or want. Neither changes how the kept jobs are ranked.
        """
        started = time.perf_counter()
        warnings = []

        if self.refresh_missing:
            refresh_job_embeddings(self.repository, self.embedder)
        jobs, distances = self._jobs_in_area(location, include_remote, remote_only,
                                             radius_miles, warnings, keywords)
        hidden = 0
        if filters:
            # Before ranking and grouping, so a page is never short and other openings never
            # list a hidden posting
            kept = [job for job in jobs if keeps(job, filters)]
            hidden = len(jobs) - len(kept)
            jobs = kept
        if not jobs and hidden:
            warnings.append("No open jobs match the education, experience, and job type "
                            "filters.")
        elif not jobs:
            warnings.append("No open jobs match the search words, place, and remote filters."
                            if (keywords or "").strip() else
                            "No active jobs match the location and remote filters.")

        vectors = load_job_vectors(self.repository, self.embedder, [j.id for j in jobs])
        summary = profile_text(profile)
        profile_vector = self._embed_profile(summary, warnings) if summary else None
        if not summary:
            warnings.append("The resume had no titles, skills, education, or certifications "
                            "to compare; results are not meaningful.")
        missing = sum(1 for j in jobs if j.id not in vectors)
        if profile_vector is not None and missing:
            warnings.append(f"{missing} of {len(jobs)} jobs have no meaning vector yet and "
                            "were ranked on skills and requirements only.")
        if occupations is None:
            warnings.append("Occupation matching was not available for this resume.")

        # SOC group (e.g. "15-2051") -> (score, title) of the matched .00 occupation
        occupation_groups: Dict[str, Tuple[float, str]] = {}
        if occupations is not None:
            for target in occupations.targets:
                occupation_groups.setdefault(
                    target.soc_code, (target.score, target.target_title)
                )

        stage = career_stage(profile)
        titles = TitleMatcher([e.title for e in profile.experience if e.title])
        # Score every job, but build the full match (with its explanation) only for the
        # jobs that are returned
        scored = []
        for job in jobs:
            semantic = None
            if profile_vector is not None and job.id in vectors:
                semantic = round(self.embedder.to_score(float(vectors[job.id] @ profile_vector)), 3)

            requirements = parse_job_requirements(job)
            skills = compare_skills(requirements, profile)
            checks = check_requirements(requirements, profile)

            occupation_fit, occupation_title = None, None
            # With no matched occupation the part is unknown for every job, not 0
            if occupation_groups and job.soc_code:
                fit = occupation_groups.get(job.soc_code[:7])
                occupation_fit = round(fit[0], 3) if fit else 0.0
                # A catch-all group ("Computer Occupations, All Other") says too little to
                # name as a reason
                if fit and not job.soc_code[:7].endswith("99"):
                    occupation_title = fit[1]

            components = {
                "semantic": semantic,
                "skills": skills.score,
                "requirements": requirements_score(checks),
                "occupation": occupation_fit,
                "title": None,
            }
            title = titles.match(job.title)
            if title is not None:
                components["title"] = title.score
            level = level_fit(job, profile, stage)
            # The shown parts are the plain shares; ranking uses the evidence-weighted ones.
            # The occupation part only lifts jobs in a matched group: the feed's codes are
            # too uneven (many good jobs are coded elsewhere or not at all) to count a
            # non-match against a job.
            ranked_parts = {**components, "skills": skills.rank_score,
                            "requirements": requirements_rank_score(checks),
                            "occupation": occupation_fit or None}
            # A posting only for students at another level ("current master's or PhD
            # student" for a bachelor's student) is one the person cannot apply to yet
            eligible = (STUDENT_MISMATCH_FACTOR if any(
                c.kind == "enrollment" and c.status == "not_met" for c in checks) else 1.0)
            score = round(combine(ranked_parts, self.weights) * level.factor * eligible, 3)
            # Ties go to the job with more evidence (more score parts known), then by id
            evidence = sum(components[name] is not None
                           for name in ("semantic", "skills", "requirements"))
            scored.append(((-score, -evidence, job.id), job, score, components, skills, checks,
                           occupation_title, level, title))

        scored.sort(key=lambda item: item[0])
        # One result per job: postings of the same job at other places go with the best one
        groups: Dict[Tuple[str, str], list] = {}
        for item in scored:
            groups.setdefault(same_job_key(item[1]), []).append(item)
        best = sorted(groups.values(), key=lambda group: group[0][0])[:top_k]
        matches = [
            JobMatch(
                job=job,
                score=score,
                semantic_similarity=components["semantic"],
                skill_match=skills.score,
                requirements_match=components["requirements"],
                occupation_fit=components["occupation"],
                title_match=components["title"],
                job_level=level.job_level,
                level_fit=level.factor,
                matched_skills=skills.matched_required + skills.matched_preferred,
                missing_skills=skills.missing_required,
                missing_preferred_skills=skills.missing_preferred,
                requirement_checks=checks,
                missing_requirements=missing_requirements(skills, checks),
                explanation=explain(skills, checks, components["semantic"], occupation_title,
                                    level.note, title_note(title)),
                distance_miles=distances.get(job.id),
                other_openings=[
                    OtherOpening(id=other.id, title=other.title, location=other.location,
                                 apply_url=other.apply_url,
                                 distance_miles=distances.get(other.id))
                    for other in _nearest_first(others, distances)[:MAX_OTHER_OPENINGS]
                ],
                other_openings_count=len(others),
                job_facts=job_facts(job),
            )
            for (_, job, score, components, skills, checks, occupation_title, level, title),
            *others in best
        ]
        studying = resume_studying(profile)
        return RecommendationResponse(
            matches=matches,
            total_jobs_searched=len(jobs),
            processing_time_ms=round((time.perf_counter() - started) * 1000, 1),
            notice=NOTICE,
            warnings=warnings,
            ranker_version=RANKER_VERSION,
            embedding_model=self.embedder.name,
            hidden_by_filters=hidden,
            resume_education=_EDUCATION_NAMES.get(resume_degree_level(profile)),
            resume_years=resume_years(profile),
            resume_studying=_EDUCATION_NAMES.get(degree_level(studying.degree))
            if studying else None,
            resume_studying_year=studying.year if studying else None,
        )
