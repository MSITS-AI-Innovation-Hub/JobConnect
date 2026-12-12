"""Tests for the education, experience, and job type filters (invented postings only)."""

import pytest

from jobconnect.api.schemas import JobPosting
from jobconnect.matching.job_filters import (
    FULL_TIME,
    INTERNSHIP,
    PART_TIME,
    JobFilters,
    is_internship,
    job_facts,
    keeps,
    schedules,
)


def job(title="Office Clerk", requirements=None, description=None, employment_type=None,
        job_id="j1"):
    return JobPosting(id=job_id, title=title, company="Example Co", requirements=requirements,
                      description=description, employment_type=employment_type)


BACHELOR_3_YEARS = job(requirements="Bachelor's degree required. 3 years of experience.")
MASTER = job(requirements="Master's degree in social work required.", job_id="m")
MASTER_OR_EQUIVALENT = job(
    requirements="Master's degree or equivalent experience.", job_id="me")
NOTHING_STATED = job(requirements="Must be friendly.", job_id="n")


class TestFromParams:
    def test_empty_is_off(self):
        assert not JobFilters.from_params()

    def test_values(self):
        filters = JobFilters.from_params("bachelor", 2, "full_time,internship", True)
        assert filters.education == 2
        assert filters.experience_years == 2
        assert filters.job_types == {FULL_TIME, INTERNSHIP}
        assert filters.stated_only

    @pytest.mark.parametrize("kwargs", [{"education": "phd"}, {"job_types": ["weekend"]}])
    def test_unknown_values_rejected(self, kwargs):
        with pytest.raises(ValueError):
            JobFilters.from_params(**kwargs)


class TestEducation:
    def test_hides_higher_degree(self):
        assert not keeps(MASTER, JobFilters(education=2))

    def test_keeps_same_or_lower_degree(self):
        assert keeps(BACHELOR_3_YEARS, JobFilters(education=2))
        assert keeps(MASTER, JobFilters(education=4))

    def test_keeps_when_equivalent_experience_accepted(self):
        assert keeps(MASTER_OR_EQUIVALENT, JobFilters(education=2))

    def test_unstated_kept_unless_stated_only(self):
        assert keeps(NOTHING_STATED, JobFilters(education=0))
        assert not keeps(NOTHING_STATED, JobFilters(education=0, stated_only=True))


class TestExperience:
    def test_hides_more_years(self):
        assert not keeps(BACHELOR_3_YEARS, JobFilters(experience_years=2))

    def test_keeps_same_years(self):
        assert keeps(BACHELOR_3_YEARS, JobFilters(experience_years=3))

    def test_unstated_kept_unless_stated_only(self):
        assert keeps(NOTHING_STATED, JobFilters(experience_years=2))
        assert not keeps(NOTHING_STATED, JobFilters(experience_years=2, stated_only=True))

    def test_both_filters_must_pass(self):
        assert not keeps(BACHELOR_3_YEARS, JobFilters(education=2, experience_years=1))


class TestSchedules:
    @pytest.mark.parametrize("employment_type, expected", [
        ("full-time", {FULL_TIME}),
        ("part-time", {PART_TIME}),
        ("full-or-part-time", {FULL_TIME, PART_TIME}),
        ("temporary", set()),
        (None, set()),
    ])
    def test_from_feed(self, employment_type, expected):
        assert schedules(job(employment_type=employment_type)) == expected

    @pytest.mark.parametrize("description, expected", [
        ("**Job Identification:** 100 **Job Schedule:** Full time **Job Category:** Clerk",
         {FULL_TIME}),
        ("Employment Type: **Part-Time** Available shifts vary.", {PART_TIME}),
        ("**Job type:** Part-Time / Full-Time **", {FULL_TIME, PART_TIME}),
        ("Position TypeFull-Time, Part-Time Pay", {FULL_TIME, PART_TIME}),
        ("The full-time salary range for this role is wide.", set()),
        ("Full or part-time enrollment in a college.", set()),
    ])
    def test_from_labeled_description(self, description, expected):
        assert schedules(job(description=description)) == expected

    def test_from_title(self):
        assert schedules(job(title="Cashier Part Time")) == {PART_TIME}

    def test_feed_wins_over_description(self):
        posting = job(employment_type="part-time", description="Job Schedule: Full time")
        assert schedules(posting) == {PART_TIME}


class TestJobTypes:
    full = job(employment_type="full-time", job_id="f")
    part = job(employment_type="part-time", job_id="p")
    unknown = job(job_id="u")
    intern = job(title="Summer 2027 Analyst Intern", job_id="i")

    def test_internship_titles(self):
        assert is_internship(self.intern)
        assert is_internship(job(title="Co-op: Plant Engineer"))
        assert not is_internship(job(title="Internal Auditor"))
        assert not is_internship(job(title="Electrical Apprentice"))

    def test_full_time_only(self):
        filters = JobFilters(job_types=frozenset({FULL_TIME}))
        assert keeps(self.full, filters)
        assert not keeps(self.part, filters)
        assert keeps(self.unknown, filters)

    def test_stated_only_drops_unknown_schedule(self):
        filters = JobFilters(job_types=frozenset({FULL_TIME}), stated_only=True)
        assert not keeps(self.unknown, filters)

    def test_internships_only(self):
        filters = JobFilters(job_types=frozenset({INTERNSHIP}))
        assert keeps(self.intern, filters)
        assert not keeps(self.full, filters)
        assert not keeps(self.unknown, filters)

    def test_internship_or_part_time(self):
        filters = JobFilters(job_types=frozenset({INTERNSHIP, PART_TIME}))
        assert keeps(self.intern, filters)
        assert keeps(self.part, filters)
        assert not keeps(self.full, filters)

    def test_no_filters_keeps_everything(self):
        for posting in (self.full, self.part, self.unknown, self.intern, MASTER):
            assert keeps(posting, JobFilters())


class TestJobFacts:
    def test_facts(self):
        facts = job_facts(job(requirements="Bachelor's degree. 3 years of experience.",
                              employment_type="full-time"))
        assert facts.education == "bachelor's degree"
        assert facts.education_strict
        assert facts.experience_years == 3
        assert facts.job_types == [FULL_TIME]

    def test_nothing_stated(self):
        facts = job_facts(NOTHING_STATED)
        assert facts.education is None
        assert facts.experience_years is None
        assert facts.job_types == []

    def test_student_posting(self):
        facts = job_facts(job(title="Research Intern", requirements=(
            "Requirements:\n- Pursuing a graduate degree (master's or PhD) in statistics.")))
        assert facts.student == "current master's or PhD student"
        assert facts.education is None

    def test_student_posting_counts_as_stated(self):
        posting = job(requirements="Requirements:\n- Currently enrolled in a nursing program.")
        assert keeps(posting, JobFilters(education=0, stated_only=True))

    def test_internship_listed(self):
        assert job_facts(job(title="Data Intern")).job_types == [INTERNSHIP]
