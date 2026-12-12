"""
Checks that job fixtures stay clearly synthetic.
"""

import json
from pathlib import Path
from urllib.parse import urlparse

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


def test_fixture_jobs_are_labeled_synthetic():
    """Every fixture job is flagged synthetic and links to a reserved example domain."""
    jobs = json.loads((FIXTURES_DIR / "sample_jobs.json").read_text())

    assert jobs
    for job in jobs:
        assert job["is_synthetic"] is True
        assert job["source"] == "fixture"
        assert urlparse(job["apply_url"]).hostname.endswith("example.org")


def test_fixture_job_ids_unique_per_source():
    """(source, source_job_id) is unique, as the ingestion spec requires."""
    jobs = json.loads((FIXTURES_DIR / "sample_jobs.json").read_text())
    keys = [(job["source"], job["source_job_id"]) for job in jobs]

    assert len(keys) == len(set(keys))
