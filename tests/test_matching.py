"""
Tests for job requirement extraction, embeddings, ranking, and explanations.

Ranking tests use the deterministic HashingEmbedder so they need no model download. They
are controlled fixture checks (clearly relevant jobs above obvious mismatches), not an
accuracy measurement. One test uses the real model and is skipped if it is not downloaded.
"""

import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select

from jobconnect.api.schemas import CandidateProfile, Education, Experience, JobPosting
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import JobEmbedding, JobRow
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.base import JobPage, JobSource
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.matching.embeddings import (
    EmbeddingModelNotFoundError,
    HashingEmbedder,
    SentenceTransformerEmbedder,
    count_without_vectors,
    profile_text,
    refresh_job_embeddings,
)
from jobconnect.matching.explain import NOTICE, explain, join_words
from jobconnect.matching.job_filters import JobFilters
from jobconnect.matching.rank import JobRecommender, RankerWeights, combine
from jobconnect.matching.requirements import (
    MET,
    NOT_FOUND,
    NOT_MET,
    check_requirements,
    compare_skills,
    description_degree,
    description_years,
    job_skill_text,
    parse_job_requirements,
    requirements_rank_score,
    requirements_score,
    resume_degree_level,
    split_requirements,
)
from jobconnect.occupations.models import OccupationMatchResult, SocTarget
from jobconnect.resumes.parse_profile import parse_resume

FIXTURES = Path(__file__).parent.parent / "data" / "fixtures"


def _job(requirements: str = "", description: str = "", title: str = "Example Job", **kw):
    return JobPosting(id="t:1", title=title, description=description,
                      requirements=requirements, **kw)


def _resume(name: str) -> CandidateProfile:
    return parse_resume((FIXTURES / f"{name}.txt").read_text())


# -- requirement extraction ------------------------------------------------------


class TestSplitRequirements:
    def test_required_and_preferred(self):
        req, pref = split_requirements("Required: SQL and Python. Preferred: Tableau.")
        assert "SQL" in req and "Tableau" not in req
        assert pref.strip() == "Tableau."

    def test_unlabeled_text_is_required(self):
        assert split_requirements("Must know SQL.") == ("Must know SQL.", "")

    def test_empty(self):
        assert split_requirements(None) == ("", "")


class TestParseJobRequirements:
    def test_negative_years_in_a_stored_profile_do_not_fail(self):
        reqs = parse_job_requirements(_job("Required: 2 years of experience."))
        profile = CandidateProfile(experience=[Experience(title="Nurse", years=-3)])
        assert check_requirements(reqs, profile)[0].status == NOT_FOUND

    def test_cached_result_follows_changed_text(self):
        first = parse_job_requirements(_job("Required: Python."))
        assert parse_job_requirements(_job("Required: Python.")) is first
        changed = parse_job_requirements(_job("Required: SQL."))
        assert changed.required_skills == ["SQL"]

    def test_skills_by_section(self):
        reqs = parse_job_requirements(_job(
            "Required: Python and SQL. Preferred: Tableau.",
            description="Build dashboards in Excel.",
        ))
        assert reqs.required_skills == ["Python", "SQL"]
        assert reqs.preferred_skills == ["Tableau"]
        assert reqs.mentioned_skills == ["Excel"]

    def test_negated_requirement_ignored(self):
        reqs = parse_job_requirements(_job("Required: Valid driver's license. No CDL required."))
        assert "CDL" not in reqs.required_skills
        assert reqs.credentials == ["Driver's license"]

    def test_lowest_degree_alternative(self):
        assert parse_job_requirements(_job("Required: An ADN or BSN.")).min_degree == 1

    @pytest.mark.parametrize("text", [
        "Required: Bachelor's degree (or commensurate experience).",
        "Required: Bachelor's degree or 4 years of related work experience.",
        "Required: In lieu of a bachelor's degree, six years of experience.",
        "Required: Bachelor's degree or an equivalent combination of education and experience.",
    ])
    def test_experience_in_place_of_degree_softens_it(self, text):
        reqs = parse_job_requirements(_job(text))
        assert reqs.min_degree == 2 and not reqs.degree_strict

    def test_preferred_sentence_in_requirements_is_not_a_minimum(self):
        reqs = parse_job_requirements(_job(
            "Bachelor's degree required.\n- Three years of teaching experience is preferred."))
        assert reqs.min_degree == 2
        assert reqs.min_years is None

    def test_degree_and_years_stays_strict(self):
        reqs = parse_job_requirements(
            _job("Required: Bachelor's degree and 2 years of experience."))
        assert reqs.min_degree == 2 and reqs.degree_strict

    @pytest.mark.parametrize("text", [
        "Required: Currently pursuing a bachelor's or master's degree in data science.",
        "Required: Bachelor's Degree In Progress.",
        "Required: Currently enrolled in a bachelor's degree program.",
        "Programs range from high school completion to bachelor's degrees, paid by the company.",
        "We offer tuition help toward an associate degree.",
    ])
    def test_degree_not_yet_held_is_not_asked(self, text):
        assert parse_job_requirements(_job(text)).min_degree is None

    def test_equivalent_experience_softens_degree(self):
        reqs = parse_job_requirements(_job("Required: Associate degree or equivalent experience."))
        assert (reqs.min_degree, reqs.degree_strict) == (1, False)

    @pytest.mark.parametrize(
        "text, years",
        [
            ("Required: 2+ years experience with SQL.", 2),
            ("Required: Three years of database administration experience.", 3),
            ("Required: six months of forklift experience.", 0.5),
            ("Required: Ability to lift 50 pounds. Must be 16 or older.", None),
            ("Required: Ability to stand for 10-hour shifts.", None),
            ("Required: Must be 18 years or older.", None),
            ("Required: No experience required; training provided.", None),
            ("Required: 3-5 years of experience.", 3),
            ("Required: 2 to 4 years in retail.", 2),
            ("Required: Five (5) years of experience.", 5),
            ("Required: 2 years of college coursework.", None),
        ],
    )
    def test_minimum_years(self, text, years):
        assert parse_job_requirements(_job(text)).min_years == years

    @pytest.mark.parametrize("text, level", [
        ("Required: Master electrician license.", None),
        ("Required: Scrum Master certification.", None),
        ("Required: Masters in Social Work.", 3),
        ("Required: BS/BA in Computer Science.", 2),
        ("Required: Must pass a background check, no bs.", None),
    ])
    def test_degree_words(self, text, level):
        assert parse_job_requirements(_job(text)).min_degree == level

    def test_labels_with_a_noun(self):
        reqs = parse_job_requirements(_job(
            "Required Qualifications: Python. Preferred Qualifications: Docker."))
        assert (reqs.required_skills, reqs.preferred_skills) == (["Python"], ["Docker"])

    def test_aws_certification_outside_welding_is_not_welding(self):
        reqs = parse_job_requirements(_job("Required: AWS certification.", title="Cloud Admin"))
        assert "AWS welding certification" not in reqs.credentials

    def test_journeyman_plumber_is_not_electrician(self):
        reqs = parse_job_requirements(_job("Required: Journeyman plumber license."))
        assert reqs.credentials == []

    @pytest.mark.parametrize("degree, level", [("Adn", 1), ("Asn", 1), ("Pharmd", 4)])
    def test_resume_degree_abbreviations(self, degree, level):
        profile = CandidateProfile(education=[Education(degree=degree)])
        assert resume_degree_level(profile) == level

    def test_preferred_experience_not_required(self):
        assert parse_job_requirements(_job("Preferred: One year of acute care.")).min_years is None

    def test_credentials_split(self):
        reqs = parse_job_requirements(_job(
            "Required: Active RN license and BLS certification. Preferred: ACLS."
        ))
        assert reqs.credentials == ["RN license", "BLS certification"]
        assert reqs.preferred_credentials == ["ACLS certification"]

    def test_welding_aws_is_not_cloud(self):
        reqs = parse_job_requirements(_job(
            "Required: Read blueprints. Preferred: AWS certification.", title="Welder"
        ))
        assert "AWS" not in reqs.preferred_skills
        assert reqs.preferred_credentials == ["AWS welding certification"]

    def test_every_fixture_job_parses(self):
        for job in _fixture_repo().search(limit=None, include_inactive=True):
            parse_job_requirements(job)


class TestCheckRequirements:
    def _profile(self, **kw):
        return CandidateProfile(**kw)

    def test_degree_states(self):
        reqs = parse_job_requirements(_job("Required: Bachelor's degree."))
        bachelor = self._profile(education=[Education(degree="Bachelor of Science")])
        associate = self._profile(education=[Education(degree="Associate of Science")])

        assert check_requirements(reqs, bachelor)[0].status == MET
        assert check_requirements(reqs, associate)[0].status == NOT_MET
        assert check_requirements(reqs, self._profile())[0].status == NOT_FOUND

    def test_degree_in_progress_is_not_met_yet(self):
        reqs = parse_job_requirements(_job("Required: Bachelor's degree."))
        later = date.today().year + 2
        student = self._profile(education=[
            Education(degree="Bachelor of Science", year=later, in_progress=True)])
        check = check_requirements(reqs, student)[0]

        assert (check.status, check.score) == (NOT_MET, 0.0)
        assert f"a bachelor's degree in progress, expected {later}" in check.detail
        assert resume_degree_level(student) == 0

    def test_degree_expected_within_a_year_gets_partial_credit(self):
        reqs = parse_job_requirements(_job("Required: Bachelor's degree."))
        soon = date.today().year + 1
        student = self._profile(education=[
            Education(degree="Bachelor of Science", year=soon, in_progress=True)])
        check = check_requirements(reqs, student)[0]
        assert (check.status, check.score) == (NOT_MET, 0.5)
        assert f"expected {soon}" in check.detail

    def test_finished_degree_counts_beside_one_in_progress(self):
        reqs = parse_job_requirements(_job("Required: Bachelor's degree."))
        grad_student = self._profile(education=[
            Education(degree="Master of Science", in_progress=True),
            Education(degree="Bachelor of Science", year=2024)])
        assert check_requirements(reqs, grad_student)[0].status == MET
        assert resume_degree_level(grad_student) == 2

    def test_lower_degree_asked_of_a_student(self):
        reqs = parse_job_requirements(_job("Required: High school diploma."))
        student = self._profile(education=[
            Education(degree="Bachelor of Science", in_progress=True)])
        assert check_requirements(reqs, student)[0].status == MET

    @pytest.mark.parametrize("text, levels", [
        ("Requirements:\n- Pursuing a graduate degree (master's or PhD) in statistics.", [3, 4]),
        ("Qualifications: Currently enrolled in a bachelor's or master's degree program.", [2, 3]),
        ("Basic Qualifications:\n- Currently enrolled as Freshman, Sophomore, or Junior.", [2]),
        ("Education: Bachelor's Degree In Progress.", [2]),
        ("Must be enrolled in a nursing program.", []),
    ])
    def test_student_postings(self, text, levels):
        reqs = parse_job_requirements(_job(text))
        assert reqs.student_required and reqs.student_levels == levels

    @pytest.mark.parametrize("text", [
        "Teach students enrolled in the flying training program.",
        "Six months of childcare experience, or currently enrolled in college.",
        "Currently pursuing or recently completed a bachelor's degree.",
        "Our school has 500 students pursuing undergraduate degrees.",
        "We offer tuition help for employees pursuing a degree.",
    ])
    def test_not_student_only(self, text):
        assert not parse_job_requirements(_job(text)).student_required

    def test_student_check(self):
        reqs = parse_job_requirements(
            _job("Requirements:\n- Pursuing a graduate degree (master's or PhD)."))
        undergrad = self._profile(education=[
            Education(degree="Bachelor of Science", in_progress=True)])
        grad = self._profile(education=[Education(degree="Master of Science", in_progress=True)])
        graduate = self._profile(education=[Education(degree="Bachelor of Science", year=2020)])

        (check,) = check_requirements(reqs, undergrad)
        assert (check.kind, check.status, check.score) == ("enrollment", NOT_MET, 0.0)
        assert check.name == "Current master's or PhD student"
        assert "a bachelor's degree in progress" in check.detail
        assert check_requirements(reqs, grad)[0].status == MET
        assert check_requirements(reqs, graduate)[0].status == NOT_FOUND

    def test_soft_degree_gets_partial_credit(self):
        reqs = parse_job_requirements(_job("Required: Associate degree or equivalent experience."))
        check = check_requirements(
            reqs, self._profile(education=[Education(degree="High School Diploma")])
        )[0]
        assert check.status == NOT_MET and check.score == 0.5
        assert "Equivalent experience" in check.detail

    def test_experience_partial(self):
        reqs = parse_job_requirements(_job("Required: 4+ years experience."))
        check = check_requirements(reqs, self._profile(experience=[Experience(years=1.0)]))[0]
        assert (check.status, check.score) == (NOT_MET, 0.25)

    def test_credential_never_inferred_from_title(self):
        reqs = parse_job_requirements(_job("Required: Active RN license."))
        title_only = self._profile(experience=[Experience(title="Registered Nurse")])
        stated = self._profile(certifications=["Registered Nurse (RN), Mississippi"])

        assert check_requirements(reqs, title_only)[0].status == NOT_FOUND
        assert check_requirements(reqs, stated)[0].status == MET

    def test_credential_from_prose_skill_not_counted(self):
        """'Analyzed BLS wage data' or 'studying for Security+' is not a certification."""
        reqs = parse_job_requirements(_job("Required: BLS certification and Security+."))
        profile = self._profile(skills=["BLS", "Security+"])

        assert [c.status for c in check_requirements(reqs, profile)] == [NOT_FOUND, NOT_FOUND]

    def test_no_requirements_score_is_none(self):
        assert requirements_score([]) is None
        assert requirements_rank_score([]) is None

    def test_few_met_checks_are_weak_evidence_for_ranking(self):
        profile = self._profile(experience=[Experience(years=6.0)],
                                education=[Education(degree="Associate of Science")],
                                certifications=["Registered Nurse (RN)", "BLS"])
        one = check_requirements(parse_job_requirements(_job("Required: 1 year experience.")),
                                 profile)
        four = check_requirements(parse_job_requirements(_job(
            "Required: Associate degree, 2 years experience, RN license, BLS certification.")),
            profile)
        assert requirements_score(one) == requirements_score(four) == 1.0
        assert requirements_rank_score(one) == pytest.approx(0.667)
        assert requirements_rank_score(four) == pytest.approx(0.833)


class TestPostingFacts:
    def test_feed_facts_are_not_requirements(self):
        reqs = parse_job_requirements(_job(
            "Required: Python and 2 years experience.\nOccupation: Customer Service "
            "Representatives\nPay: $15.00 to $18.00 per hour\nWork hours per week: 40\n"
            "Minimum age: 18"))
        assert reqs.required_skills == ["Python"]
        assert reqs.min_years == 2

    def test_occupation_label_alone_asks_nothing(self):
        reqs = parse_job_requirements(_job("Occupation: Customer Service Representatives"))
        assert reqs.required_skills == [] and reqs.min_years is None


class TestDescriptionRequirements:
    """Years and degrees read from the description when the requirements state none."""

    def test_years_next_to_experience(self):
        assert description_years("You bring 5+ years of experience with Python.") == 5
        assert description_years("Experience: A minimum of one (1) year in a clinic.") == 1
        assert description_years("Requires 3-5 years of relevant field experience.") == 3

    def test_highest_stated_minimum_counts(self):
        text = "+ 2 years of Python experience + 4 years of SQL experience"
        assert description_years(text) == 4

    def test_years_not_asked_of_the_applicant(self):
        assert description_years("We have 30 years of experience serving customers.") is None
        assert description_years("Founded 40 years ago, we build tools.") is None
        assert description_years("2 years of experience is a plus.") is None
        assert description_years("Duties: stock shelves. Preferred Qualifications: 3 years of "
                                 "retail experience.") is None
        assert description_years("No experience required. 2 years of experience helps.") is None
        assert description_years("0-6 months of experience.") is None
        assert description_years("Must be 18 years old. Pay depends on experience.") is None

    def test_years_in_employer_sections_ignored(self):
        text = "**About Example Co** Example Co has 25 years of experience. **The role** Drive."
        assert description_years(text, "Example Co") is None

    @pytest.mark.parametrize("text, years", [
        ("Minimum of 8 years with BS/BA; Minimum of 6 years with MS/MA; Minimum of 3 years "
         "with PhD.", 8),
        ("Qualifications: 10+ years with an MBA in finance.", 10),
        ("Requires 1+ years with MS Office and Teams.", None),
        ("Must be at least 18 years of age with a high school diploma.", None),
    ])
    def test_years_tied_to_a_degree(self, text, years):
        assert description_years(text) == years

    def test_degree_from_description(self):
        assert description_degree("Bachelor's degree in Computer Science required.") == (2, True)
        assert description_degree("High school diploma or equivalent.") == (0, False)
        assert description_degree("We value our master's degree holders.") == (None, True)
        assert description_degree("Duties include filing.") == (None, True)

    def test_requirements_field_wins(self):
        job = _job("Required: 1 year experience.",
                   description="You bring 6 years of experience and a Bachelor's degree.")
        reqs = parse_job_requirements(job)
        assert reqs.min_years == 1
        assert reqs.min_degree == 2  # the requirements state no degree, so the description's

    def test_description_fills_in(self):
        reqs = parse_job_requirements(_job(
            "Occupation: Software Developers",
            description="What you bring: + 5+ years of experience building web apps "
                        "+ Bachelor's degree in a related field"))
        assert (reqs.min_years, reqs.min_degree) == (5, 2)


class TestCompareSkills:
    def test_required_weighs_double(self):
        reqs = parse_job_requirements(_job("Required: Python and SQL. Preferred: Tableau."))
        result = compare_skills(reqs, CandidateProfile(skills=["python", "Tableau"]))

        assert result.missing_required == ["SQL"]
        assert result.score == pytest.approx(3 / 5, abs=0.001)

    def test_no_skills_in_posting(self):
        reqs = parse_job_requirements(_job("Required: Friendly attitude."))
        result = compare_skills(reqs, CandidateProfile(skills=["Python"]))

        assert result.score is None
        assert result.rank_score == 0.5  # neutral for ranking, not left out

    def test_few_skills_are_weak_evidence_for_ranking(self):
        one = compare_skills(parse_job_requirements(_job(description="Uses Python daily.")),
                             CandidateProfile(skills=["Python"]))
        many = compare_skills(
            parse_job_requirements(_job("Required: Python, SQL, Excel, and Tableau.")),
            CandidateProfile(skills=["Python", "SQL", "Excel", "Tableau"]))

        assert one.score == many.score == 1.0  # the share shown to people is unchanged
        assert one.rank_score == pytest.approx(0.6)
        assert many.rank_score == pytest.approx(0.9)

    def test_missing_skills_rank_below_neutral(self):
        reqs = parse_job_requirements(_job("Required: Python, SQL, and Tableau."))
        result = compare_skills(reqs, CandidateProfile(skills=["Welding"]))

        assert result.score == 0.0
        assert result.rank_score == pytest.approx(1 / 8)


class TestJobSkillText:
    """Skills named in text about the employer are not asked of the applicant."""

    def test_drops_employer_sections_and_sentences(self):
        text = (
            "**Our company**\nAt Example Corp, we build tools with Kubernetes and Rust.\n"
            "**What you will do**\nBuild reports in Python and SQL.\n"
            "**Benefits**\nHealth, dental, and a 401(k).\n"
            "Example Corp's workforce includes machine learning experts; engineers; analysts.\n"
            "We are an equal opportunity employer. Contact our Talent Acquisition team."
        )
        kept = job_skill_text(text, "Example Corp, Inc.")

        assert "Python and SQL" in kept
        for gone in ("Kubernetes", "machine learning", "401", "Talent Acquisition"):
            assert gone not in kept

    def test_keeps_job_sections_and_one_per_line_lists(self):
        text = "About the role\nYou will build models.\nSkills\nPython\nSQL\n"
        kept = job_skill_text(text, "Example Corp")

        assert "build models" in kept and "Python" in kept and "SQL" in kept

    def test_mentioned_skills_skip_the_company_blurb(self):
        job = _job(description=(
            "Example Corp is a leading provider of machine learning services. "
            "You will write Python scripts."), company="Example Corp")
        reqs = parse_job_requirements(job)

        assert "Python" in reqs.mentioned_skills
        assert "Machine learning" not in reqs.mentioned_skills

    def test_without_company_or_text(self):
        assert job_skill_text(None) == ""
        assert "Python" in job_skill_text("Write Python scripts.", None)


# -- scoring and explanations ------------------------------------------------------


class TestCombine:
    def test_weighted_average(self):
        components = {"semantic": 1.0, "skills": 0.5, "requirements": 0.0, "occupation": None}
        assert combine(components, RankerWeights()) == pytest.approx(0.65)

    def test_unknown_components_renormalize(self):
        components = {"semantic": 0.8, "skills": None, "requirements": None, "occupation": None}
        assert combine(components, RankerWeights()) == pytest.approx(0.8)

    def test_zero_weight_ignored(self):
        components = {"semantic": 0.5, "skills": None, "requirements": None, "occupation": 1.0}
        assert combine(components, RankerWeights(occupation=0.0)) == pytest.approx(0.5)

    def test_nothing_known(self):
        assert combine({"semantic": None}, RankerWeights()) == 0.0


class TestExplain:
    def test_join_words(self):
        assert join_words(["A"]) == "A"
        assert join_words(["A", "B"]) == "A and B"
        assert join_words(["A", "B", "C"]) == "A, B, and C"

    def test_grounded_wording(self):
        reqs = parse_job_requirements(_job("Required: Python and Tableau. Preferred: SQL."))
        skills = compare_skills(reqs, CandidateProfile(skills=["Python"]))
        text = explain(skills, [], semantic=0.2)

        assert "This job asks for Python, which is in your resume." in text
        assert "Tableau is required but was not found in your resume." in text
        assert "SQL is preferred but was not found in your resume." in text
        assert "lack" not in text.lower()

    def test_semantic_sentence_when_nothing_else(self):
        reqs = parse_job_requirements(_job("Required: Friendly attitude."))
        text = explain(compare_skills(reqs, CandidateProfile()), [], semantic=0.4)
        assert text == "The job description is somewhat related to your resume."


# -- embeddings ---------------------------------------------------------------------


class ListSource(JobSource):
    name = "testsrc"
    full_snapshot = True

    def __init__(self, records):
        self.records = records

    def fetch_page(self, cursor=None, updated_since=None):
        return JobPage(records=self.records)


def _record(job_id, description):
    return {"source_job_id": job_id, "title": "Analyst", "description": description}


class TestEmbeddings:
    def test_hashing_embedder_is_deterministic_unit_length(self):
        embedder = HashingEmbedder()
        a, b = embedder.embed(["Python and SQL reports", "Python and SQL reports"])

        assert np.allclose(a, b)
        assert np.linalg.norm(a) == pytest.approx(1.0)

    def test_refresh_only_recomputes_changed_jobs(self, tmp_path):
        repo = JobRepository.from_url(f"sqlite:///{tmp_path / 'e.db'}")
        embedder = HashingEmbedder()
        ingest(ListSource([_record("A", "Build reports."), _record("B", "Drive trucks.")]), repo)

        assert refresh_job_embeddings(repo, embedder) == 2
        assert refresh_job_embeddings(repo, embedder) == 0
        assert repo.stale_embedding_ids() == []

        ingest(ListSource([_record("A", "Build dashboards."), _record("B", "Drive trucks.")]), repo)
        assert repo.stale_embedding_ids() == ["testsrc:A"]
        assert refresh_job_embeddings(repo, embedder) == 1
        assert repo.stale_embedding_ids() == []

    def test_vectors_stored_per_model(self, tmp_path):
        repo = JobRepository.from_url(f"sqlite:///{tmp_path / 'e.db'}")
        ingest(ListSource([_record("A", "Build reports.")]), repo)
        refresh_job_embeddings(repo, HashingEmbedder(64))
        other = HashingEmbedder(32)
        other.name = "other-model"
        refresh_job_embeddings(repo, other)

        with repo.session() as session:
            models = sorted(e.model for e in session.scalars(select(JobEmbedding)))
        assert models == ["hashing-bow-v1", "other-model"]

    def test_missing_model_has_clear_error(self):
        embedder = SentenceTransformerEmbedder("example-org/model-that-does-not-exist")
        with pytest.raises(EmbeddingModelNotFoundError, match="download_model.py"):
            embedder.embed(["text"])

    def test_missing_package_has_clear_error(self, monkeypatch):
        # The AWS image does not install sentence-transformers
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        embedder = SentenceTransformerEmbedder()
        with pytest.raises(EmbeddingModelNotFoundError, match="EMBEDDING_PROVIDER=bedrock"):
            embedder.prepare()

    def test_profile_text(self):
        text = profile_text(_resume("sample_resume_nurse"))
        assert text.startswith("Job titles: Registered Nurse, Patient Care Technician.")
        assert "Associate of Science in Nursing" in text
        assert "@" not in text  # no contact details

    def test_score_mapping_is_fixed(self):
        embedder = SentenceTransformerEmbedder()
        assert embedder.to_score(0.10) == 0.0
        assert embedder.to_score(0.80) == 1.0
        assert embedder.to_score(0.425) == pytest.approx(0.5)


# -- ranking ------------------------------------------------------------------------

_REPO = {}


def _fixture_repo() -> JobRepository:
    """One shared in-memory database with the synthetic fixture jobs."""
    if "repo" not in _REPO:
        repo = JobRepository.from_url("sqlite://")
        ingest(FixtureJobSource(), repo)
        _REPO["repo"] = repo
    return _REPO["repo"]


@pytest.fixture(scope="module")
def recommender() -> JobRecommender:
    return JobRecommender(_fixture_repo(), HashingEmbedder())


def _ranked_ids(recommender, resume, **kw):
    result = recommender.recommend(_resume(resume), top_k=100, **kw)
    return [m.job.id.split(":")[1] for m in result.matches]


def _above(ids, relevant, mismatches):
    worst_relevant = max(ids.index(r) for r in relevant)
    best_mismatch = min(ids.index(m) for m in mismatches)
    return worst_relevant < best_mismatch


class TestControlledRanking:
    """Clearly relevant postings rank above obvious mismatches for each fixture resume."""

    @pytest.mark.parametrize(
        "resume, relevant, mismatches",
        [
            ("sample_resume", ["MS-DA-001", "MS-BI-002"],
             ["MS-CDL-008", "MS-RN-006", "MS-WLD-019", "MS-COOK-031"]),
            ("sample_resume_software_engineer", ["MS-SW-004", "MS-WEB-025"],
             ["MS-RN-006", "MS-CDL-008", "MS-CSH-018", "MS-ELC-020"]),
            ("sample_resume_nurse", ["MS-RN-006", "MS-LPN-007"],
             ["MS-SW-004", "MS-WLD-019", "MS-DBA-027", "MS-CDL-008"]),
            ("sample_resume_truck_driver", ["MS-CDL-008", "MS-DEL-009"],
             ["MS-SW-004", "MS-RN-006", "MS-STAT-035", "MS-ACC-014"]),
            ("sample_resume_retail", ["MS-CSR-016"],
             ["MS-DBA-027", "MS-RN-006", "MS-WLD-019", "MS-STAT-035"]),
        ],
    )
    def test_relevant_above_mismatches(self, recommender, resume, relevant, mismatches):
        assert _above(_ranked_ids(recommender, resume), relevant, mismatches)

    def test_best_match_first(self, recommender):
        assert _ranked_ids(recommender, "sample_resume")[0] == "MS-DA-001"
        assert _ranked_ids(recommender, "sample_resume_nurse")[0] == "MS-RN-006"
        assert _ranked_ids(recommender, "sample_resume_truck_driver")[0] == "MS-CDL-008"


class TestRecommendationOutput:
    def test_reproducible(self, recommender):
        profile = _resume("sample_resume")
        first = recommender.recommend(profile).matches
        second = recommender.recommend(profile).matches
        assert [(m.job.id, m.score) for m in first] == [(m.job.id, m.score) for m in second]

    def test_scores_sorted_and_in_range(self, recommender):
        matches = recommender.recommend(_resume("sample_resume"), top_k=100).matches
        scores = [m.score for m in matches]
        assert scores == sorted(scores, reverse=True)
        assert all(0.0 <= s <= 1.0 for s in scores)

    def test_inactive_jobs_never_recommended(self, recommender):
        assert "MS-DE-036" not in _ranked_ids(recommender, "sample_resume_retail")

    def test_missing_skills_accurate(self, recommender):
        result = recommender.recommend(_resume("sample_resume_company_first"), top_k=100)
        analyst = next(m for m in result.matches if m.job.id == "fixture:MS-DA-001")

        assert set(analyst.missing_skills) == {"Power BI", "Tableau"}
        assert {"Python", "SQL"} <= set(analyst.matched_skills)
        assert "Tableau (skill not found in resume)" in analyst.missing_requirements

    def test_license_not_found_reported(self, recommender):
        result = recommender.recommend(_resume("sample_resume_nurse"), top_k=100)
        lpn = next(m for m in result.matches if m.job.id == "fixture:MS-LPN-007")

        assert "LPN license (not found in resume)" in lpn.missing_requirements
        assert "it was not found in the resume's certifications" in lpn.explanation

    def test_notice_and_metadata(self, recommender):
        result = recommender.recommend(_resume("sample_resume"))
        assert result.notice == NOTICE
        assert result.embedding_model == "hashing-bow-v1"
        assert result.total_jobs_searched == 35

    def test_top_k_and_location(self, recommender):
        result = recommender.recommend(_resume("sample_resume"), top_k=3, location="Hattiesburg")
        assert len(result.matches) == 3
        assert all(
            "Hattiesburg" in (m.job.location or "") or m.job.remote_type == "remote"
            for m in result.matches
        )

    def test_filters_hide_jobs_and_keep_order(self, recommender):
        profile = _resume("sample_resume")
        everything = recommender.recommend(profile, top_k=100)
        filters = JobFilters(experience_years=1)
        result = recommender.recommend(profile, top_k=100, filters=filters)

        assert result.hidden_by_filters > 0
        assert (result.total_jobs_searched
                == everything.total_jobs_searched - result.hidden_by_filters)
        kept = {m.job.id for m in result.matches}
        for match in result.matches:
            asked = match.job_facts.experience_years
            assert asked is None or asked <= 1
        # The kept jobs keep their order and scores
        assert [(m.job.id, m.score) for m in everything.matches if m.job.id in kept] == [
            (m.job.id, m.score) for m in result.matches]

    def test_no_filters_change_nothing(self, recommender):
        profile = _resume("sample_resume")
        plain = recommender.recommend(profile, top_k=100)
        empty = recommender.recommend(profile, top_k=100, filters=JobFilters())
        assert [(m.job.id, m.score) for m in plain.matches] == [
            (m.job.id, m.score) for m in empty.matches]
        assert empty.hidden_by_filters == 0

    def test_filters_hiding_everything_warn(self, recommender):
        # The fixture jobs have no internships
        filters = JobFilters(job_types=frozenset({"internship"}))
        result = recommender.recommend(_resume("sample_resume"), filters=filters)
        assert result.matches == []
        assert result.hidden_by_filters == 35
        assert any("education, experience, and job type" in w for w in result.warnings)

    def test_resume_facts_for_filters(self, recommender):
        result = recommender.recommend(_resume("sample_resume_nurse"))
        assert result.resume_education in {"associate", "bachelor"}
        assert result.resume_years is not None

    def test_posting_for_other_students_ranks_lower(self):
        from jobconnect.matching.rank import STUDENT_MISMATCH_FACTOR

        text = "Statistics internship analyzing survey data with Python and SQL."
        repo = JobRepository.from_url("sqlite://")
        ingest(ListSource([
            {**_record("open", text), "requirements": "Python and SQL."},
            {**_record("masters", text),
             "requirements": "Python and SQL.\n- Pursuing a master's degree in statistics."},
        ]), repo)
        student = CandidateProfile(skills=["Python", "SQL"], education=[
            Education(degree="Bachelor of Science", in_progress=True)])
        result = JobRecommender(repo, HashingEmbedder()).recommend(student, top_k=5)
        scores = {m.job.id.split(":")[-1]: m for m in result.matches}

        assert [m.job.id.split(":")[-1] for m in result.matches] == ["open", "masters"]
        check = scores["masters"].requirement_checks[0]
        assert (check.kind, check.status) == ("enrollment", NOT_MET)
        assert scores["masters"].score < scores["open"].score * STUDENT_MISMATCH_FACTOR + 0.01

    def test_without_occupations_warns(self, recommender):
        result = recommender.recommend(_resume("sample_resume"))
        assert any("Occupation matching was not available" in w for w in result.warnings)
        assert all(m.occupation_fit is None for m in result.matches)

    def test_occupation_match_lifts_by_default(self, recommender):
        occupations = OccupationMatchResult(
            catalog_version="test",
            targets=[SocTarget(target_code="15-2051.00", target_title="Data Scientists",
                               soc_code="15-2051", score=0.9, source_codes=["15-2051.00"])],
        )
        profile = _resume("sample_resume")
        with_occ = {m.job.id: m for m in
                    recommender.recommend(profile, top_k=100, occupations=occupations).matches}
        without = {m.job.id: m for m in recommender.recommend(profile, top_k=100).matches}
        analyst = with_occ["fixture:MS-DA-001"]

        assert analyst.occupation_fit == 0.9
        assert "Data Scientists" in analyst.explanation
        assert analyst.score > without["fixture:MS-DA-001"].score

        # A job in another group, or with no occupation code, is neither lifted nor lowered
        other = next(m for m in with_occ.values() if m.job.soc_code
                     and not m.job.soc_code.startswith("15-2051"))
        uncoded = with_occ["fixture:MS-MLE-028"]
        assert other.occupation_fit == 0.0 and other.score == without[other.job.id].score
        assert uncoded.occupation_fit is None  # shown as unknown
        assert uncoded.score == without["fixture:MS-MLE-028"].score

    def test_no_matched_occupation_changes_nothing(self, recommender):
        profile = _resume("sample_resume")
        empty = OccupationMatchResult(catalog_version="test", targets=[])
        assert ([m.score for m in recommender.recommend(profile, occupations=empty).matches]
                == [m.score for m in recommender.recommend(profile).matches])

    def test_occupation_weight_can_be_enabled(self):
        occupations = OccupationMatchResult(
            catalog_version="test",
            targets=[SocTarget(target_code="29-1141.00", target_title="Registered Nurses",
                               soc_code="29-1141", score=1.0, source_codes=["29-1141.00"])],
        )
        profile = _resume("sample_resume")

        def rn_score(weights):
            result = JobRecommender(_fixture_repo(), HashingEmbedder(), weights).recommend(
                profile, top_k=100, occupations=occupations
            )
            return next(m.score for m in result.matches if m.job.id == "fixture:MS-RN-006")

        assert rn_score(RankerWeights(occupation=0.5)) > rn_score(RankerWeights())

    def test_empty_profile_warns(self, recommender):
        result = recommender.recommend(CandidateProfile())
        assert any("not meaningful" in w for w in result.warnings)

    def test_no_matching_location(self, recommender):
        result = recommender.recommend(
            _resume("sample_resume"), location="Nowhere", include_remote=False
        )
        assert result.matches == []
        assert any("No active jobs" in w for w in result.warnings)

    def test_resume_vector_not_stored(self, recommender):
        recommender.recommend(_resume("sample_resume"))
        with _fixture_repo().session() as session:
            stored_ids = {e.job_id for e in session.scalars(select(JobEmbedding))}
            job_ids = set(session.scalars(select(JobRow.id)))
        assert stored_ids <= job_ids


def _model_available() -> bool:
    try:
        SentenceTransformerEmbedder().embed(["check"])
        return True
    except EmbeddingModelNotFoundError:
        return False


@pytest.mark.skipif(not _model_available(),
                    reason="embedding model not downloaded (python scripts/download_model.py)")
def test_real_model_top_matches():
    """With the real model, each fixture resume's obvious job is first."""
    recommender = JobRecommender(_fixture_repo(), SentenceTransformerEmbedder())
    expected = {
        "sample_resume": "MS-DA-001",
        "sample_resume_software_engineer": "MS-SW-004",
        "sample_resume_nurse": "MS-RN-006",
        "sample_resume_truck_driver": "MS-CDL-008",
        "sample_resume_retail": "MS-CSR-016",
    }
    for resume, job_id in expected.items():
        assert _ranked_ids(recommender, resume)[0] == job_id, resume
    retail_top3 = _ranked_ids(recommender, "sample_resume_retail")[:3]
    assert "MS-RET-017" in retail_top3


class FailingEmbedder(HashingEmbedder):
    """Embeds jobs normally but fails on the resume, or after a number of job texts."""

    name = "failing-test-embedder"

    def __init__(self, fail_query=False, fail_after=None):
        super().__init__()
        self.fail_query = fail_query
        self.fail_after = fail_after
        self.embedded = 0

    def embed(self, texts):
        if self.fail_after is not None and self.embedded + len(texts) > self.fail_after:
            raise TimeoutError("simulated network timeout")
        self.embedded += len(texts)
        return super().embed(texts)

    def embed_query(self, texts):
        if self.fail_query:
            raise TimeoutError("simulated network timeout")
        return super().embed(texts)


def _fresh_repo() -> JobRepository:
    repo = JobRepository.from_url("sqlite://")
    ingest(FixtureJobSource(), repo)
    return repo


class TestRequestSafety:
    def test_vectors_kept_when_a_later_batch_fails(self):
        repo = _fresh_repo()
        with pytest.raises(TimeoutError):
            refresh_job_embeddings(repo, FailingEmbedder(fail_after=20), batch_size=10)
        with repo.session() as session:
            stored = session.scalars(
                select(JobEmbedding).where(JobEmbedding.model == "failing-test-embedder")
            ).all()
        assert len(stored) == 20
        assert refresh_job_embeddings(repo, FailingEmbedder()) == 15  # only the rest

    def test_no_refresh_when_disabled(self):
        repo = _fresh_repo()
        embedder = FailingEmbedder()
        result = JobRecommender(repo, embedder, refresh_missing=False).recommend(
            _resume("sample_resume_nurse"), top_k=3
        )
        assert embedder.embedded == 0
        assert all(m.semantic_similarity is None for m in result.matches)
        assert any("35 of 35 jobs have no meaning vector" in w for w in result.warnings)

    def test_embedding_failure_degrades_to_skills_and_requirements(self):
        repo = _fresh_repo()
        result = JobRecommender(repo, FailingEmbedder(fail_query=True)).recommend(
            _resume("sample_resume_nurse"), top_k=3
        )
        assert result.matches[0].job.id == "fixture:MS-RN-006"
        assert all(m.semantic_similarity is None for m in result.matches)
        assert any("meaning score is unavailable" in w for w in result.warnings)


class CountingEmbedder(FailingEmbedder):
    """Counts resume embeddings."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.queries = 0

    def embed_query(self, texts):
        self.queries += 1
        return super().embed_query(texts)


class TestResumeVector:
    def test_same_resume_is_embedded_once(self):
        embedder = CountingEmbedder()
        recommender = JobRecommender(_fixture_repo(), embedder)
        recommender.recommend(_resume("sample_resume"))
        recommender.recommend(_resume("sample_resume"), location="Jackson")
        assert embedder.queries == 1

    def test_failure_pauses_the_embedding_service(self):
        embedder = CountingEmbedder(fail_query=True)
        recommender = JobRecommender(_fixture_repo(), embedder)
        first = recommender.recommend(_resume("sample_resume"))
        second = recommender.recommend(_resume("sample_resume_nurse"))
        assert embedder.queries == 1
        assert any("meaning score is unavailable" in w for w in second.warnings)
        assert first.matches and second.matches

    def test_changed_job_is_scored_without_its_old_vector(self):
        repo = _fresh_repo()
        embedder = HashingEmbedder()
        refresh_job_embeddings(repo, embedder)
        with repo.session() as session:
            row = session.get(JobRow, "fixture:MS-RN-006")
            row.embedding_stale = True
            session.commit()

        result = JobRecommender(repo, embedder, refresh_missing=False).recommend(
            _resume("sample_resume_nurse"), top_k=50)
        nurse = next(m for m in result.matches if m.job.id == "fixture:MS-RN-006")
        assert nurse.semantic_similarity is None
        assert count_without_vectors(repo, embedder) == 1
        assert any("no meaning vector" in w for w in result.warnings)

