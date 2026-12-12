"""
Tests for the job level check (matching/level.py) and its effect on ranking.

All titles, profiles, and postings are made up.
"""

import pytest

from jobconnect.api.schemas import CandidateProfile, Experience, JobPosting
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.base import JobPage, JobSource
from jobconnect.matching.embeddings import HashingEmbedder
from jobconnect.matching.level import (
    EARLY,
    EXPERIENCED,
    INTERNSHIP,
    LEADERSHIP,
    MID,
    SEASONED,
    SENIOR,
    career_stage,
    job_level,
    level_fit,
)
from jobconnect.matching.rank import JobRecommender


def _profile(*jobs):
    return CandidateProfile(skills=["Python", "SQL"],
                            experience=[Experience(title=t, years=y) for t, y in jobs])


def _job(title):
    return JobPosting(id="t:1", title=title, description="Work with Python and SQL.")


class TestJobLevel:
    @pytest.mark.parametrize("title, level", [
        ("Summer 2027 Data Science Intern", INTERNSHIP),
        ("Registered Nurse Apprenticeship Program", INTERNSHIP),
        ("Co-op - Marketing Analytics", INTERNSHIP),
        ("Principal Applied Scientist", LEADERSHIP),
        ("Associate Director, Data Science", LEADERSHIP),
        ("Head of Platform", LEADERSHIP),
        ("Staff Software Engineer, Payments", LEADERSHIP),
        ("Staff AI & Data Engineer", LEADERSHIP),
        ("Senior Data Analyst", SENIOR),
        ("Sr. Accountant", SENIOR),
        ("Lead Specialist, Example Science", SENIOR),
        ("Store Manager", SENIOR),
        ("Data Analyst", None),
        ("Internal Auditor", None),
        ("Staff Nurse", None),
        ("Sales Associate", None),
    ])
    def test_reads_only_clear_title_words(self, title, level):
        assert job_level(title) == level


class TestCareerStage:
    def test_by_years(self):
        assert career_stage(_profile(("Analyst", 1.5))) == EARLY
        assert career_stage(_profile(("Analyst", 3.0))) == MID
        assert career_stage(_profile(("Analyst", 4.0), ("Clerk", 2.0))) == EXPERIENCED
        assert career_stage(_profile(("Analyst", 12.0))) == SEASONED

    def test_only_internships_and_student_roles_is_early(self):
        profile = _profile(("Data Science Intern", 1.5), ("Graduate Research Assistant", 2.0))
        assert career_stage(profile) == EARLY

    def test_unknown_without_dates(self):
        assert career_stage(_profile(("Analyst", None))) is None
        assert career_stage(CandidateProfile()) is None


class TestLevelFit:
    def test_leadership_role_for_early_career_is_lowered_with_a_note(self):
        fit = level_fit(_job("Principal Data Scientist"), _profile(("Data Intern", 1.0)))

        assert fit.job_level == LEADERSHIP
        assert fit.factor < 1.0
        assert fit.note == ("The title suggests a leadership role, and your resume shows "
                            "about 1 year of work experience.")

    def test_internship_for_experienced_is_lowered(self):
        fit = level_fit(_job("Nursing Apprentice"), _profile(("Registered Nurse", 6.0)))

        assert fit.factor < 1.0
        assert "an internship or apprenticeship" in fit.note

    def test_fitting_or_unknown_levels_keep_the_score(self):
        early = _profile(("Data Intern", 1.0))
        assert level_fit(_job("Data Science Intern"), early).factor == 1.0
        assert level_fit(_job("Data Analyst"), early).factor == 1.0
        assert level_fit(_job("Senior Data Analyst"), _profile(("Analyst", 7.0))).factor == 1.0
        assert level_fit(_job("Director of Data"), _profile(("Analyst", 15.0))).factor == 1.0
        unknown = level_fit(_job("Principal Data Scientist"), _profile(("Analyst", None)))
        assert unknown.factor == 1.0 and unknown.note is None


class ListSource(JobSource):
    name = "lvl"
    full_snapshot = True

    def __init__(self, records):
        self.records = records

    def fetch_page(self, cursor=None, updated_since=None):
        return JobPage(records=self.records)


def test_ranking_moves_a_leadership_role_below_an_equal_internship(tmp_path):
    text = "Build reports with Python and SQL for the example team."
    repository = JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")
    ingest(ListSource([
        {"source_job_id": "1", "title": "Principal Data Analyst", "description": text},
        {"source_job_id": "2", "title": "Data Analyst Intern", "description": text},
    ]), repository)
    recommender = JobRecommender(repository, HashingEmbedder())

    matches = recommender.recommend(_profile(("Data Intern", 0.5)), top_k=2).matches

    assert [m.job.title for m in matches] == ["Data Analyst Intern", "Principal Data Analyst"]
    principal = matches[1]
    assert principal.job_level == LEADERSHIP and principal.level_fit < 1.0
    assert "The title suggests a leadership role" in principal.explanation
    assert matches[0].level_fit == 1.0
