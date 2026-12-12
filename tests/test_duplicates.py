"""Tests for showing postings of the same job as one result (invented postings only)."""

from jobconnect.api.schemas import CandidateProfile, Experience, JobPosting
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources.base import JobPage, JobSource
from jobconnect.matching.duplicates import same_job_key
from jobconnect.matching.embeddings import HashingEmbedder
from jobconnect.matching.rank import JobRecommender


def _job(title, company="Example Stores", location="Exampletown, MS", job_id="t:1"):
    return JobPosting(id=job_id, title=title, company=company, location=location)


class TestSameJobKey:
    def test_store_number_and_own_town_left_out(self):
        a = _job("SALES ASSOCIATE in EXAMPLETOWN MS S00001", location="Exampletown, MS")
        b = _job("SALES ASSOCIATE in OTHERTOWN MS S00002", location="Othertown, MS")
        assert same_job_key(a) == same_job_key(b) == ("example stores", "sales associate")

    def test_store_town_in_title_left_out(self):
        a = _job("SALES ASSOCIATE in NORTH EXAMPLE MS S00003", location="Southville, MS")
        b = _job("SALES ASSOCIATE in OTHERTOWN MS S00004", location="Westburg, MS")
        assert same_job_key(a) == same_job_key(b)

    def test_requisition_codes_left_out(self):
        a = _job("Medical Assistant | Example Clinic JR000001")
        b = _job("Medical Assistant | Example Clinic JR000002")
        assert same_job_key(a) == same_job_key(b)

    def test_level_numbers_kept(self):
        assert same_job_key(_job("Process Analyst 3 (00001)")) != same_job_key(
            _job("Process Analyst 4 (00002)"))

    def test_different_employer_or_title_differs(self):
        assert same_job_key(_job("Sales Associate")) != same_job_key(
            _job("Sales Associate", company="Other Co"))
        assert same_job_key(_job("Medical Assistant | Cancer Center")) != same_job_key(
            _job("Medical Assistant | Orthopedics"))

    def test_unnamed_employer_never_grouped(self):
        for company in ("Confidential Employer", "", None):
            a = _job("Farm Worker", company=company, job_id="t:1")
            b = _job("Farm Worker", company=company, job_id="t:2")
            assert same_job_key(a) != same_job_key(b)

    def test_title_of_only_numbers_kept(self):
        assert same_job_key(_job("12345"))[1] == "12345"


class ListSource(JobSource):
    name = "testsrc"
    full_snapshot = True

    def __init__(self, records):
        self.records = records

    def fetch_page(self, cursor=None, updated_since=None):
        return JobPage(records=self.records)


def _record(job_id, title, location, company="Example Stores"):
    return {"source_job_id": job_id, "title": title, "company": company, "location": location,
            "description": "Help customers, run the register, and stock shelves.",
            "apply_url": f"https://example.com/{job_id}"}


def test_same_job_is_one_result_with_other_openings():
    repo = JobRepository.from_url("sqlite://")
    ingest(ListSource([
        _record("a", "SALES ASSOCIATE in EXAMPLETOWN MS S1", "Exampletown, MS"),
        _record("b", "SALES ASSOCIATE in OTHERTOWN MS S2", "Othertown, MS"),
        _record("c", "SALES ASSOCIATE in WESTBURG MS S3", "Westburg, MS"),
        _record("d", "Store Manager", "Westburg, MS"),
        _record("e", "Cashier", "Westburg, MS", company="Other Co"),
    ]), repo)
    profile = CandidateProfile(skills=["Customer service"],
                               experience=[Experience(title="Sales Associate")])
    result = JobRecommender(repo, HashingEmbedder()).recommend(profile, top_k=10)

    titles = [m.job.title for m in result.matches]
    assert len(titles) == 3  # the three sales associate postings are one result
    sales = next(m for m in result.matches if m.job.title.startswith("SALES ASSOCIATE"))
    assert len(sales.other_openings) == sales.other_openings_count == 2
    assert {o.location for o in sales.other_openings} | {sales.job.location} == {
        "Exampletown, MS", "Othertown, MS", "Westburg, MS"}
    assert all(o.apply_url for o in sales.other_openings)
    assert all(not m.other_openings for m in result.matches if m is not sales)
    assert result.total_jobs_searched == 5


def test_top_k_counts_distinct_jobs():
    repo = JobRepository.from_url("sqlite://")
    ingest(ListSource([_record(str(i), f"Sales Associate S{i}", "Westburg, MS") for i in range(5)]
                      + [_record("x", "Cashier", "Westburg, MS", company="Other Co")]), repo)
    result = JobRecommender(repo, HashingEmbedder()).recommend(CandidateProfile(), top_k=2)
    assert len(result.matches) == 2
    assert sum(1 + len(m.other_openings) for m in result.matches) == 6


def test_other_openings_nearest_first_with_a_place():
    from jobconnect.matching.rank import _nearest_first
    items = [(None, _job("A", job_id=i)) for i in ("a", "b", "c")]
    assert [j.id for j in _nearest_first(items, {"a": 30.0, "b": 5.0})] == ["b", "a", "c"]
    assert [j.id for j in _nearest_first(items, {"a": 3.0, "c": 0.0})] == ["c", "a", "b"]
    assert [j.id for j in _nearest_first(items, {})] == ["a", "b", "c"]
