"""
Shared test setup.
"""

import pytest

from jobconnect.config import settings
from jobconnect.resumes import parse_profile


@pytest.fixture(autouse=True)
def rule_based_parser_by_default(monkeypatch):
    """Tests never reach Bedrock, even if .env selects the LLM parser."""
    monkeypatch.delenv("RESUME_PARSER_TYPE", raising=False)
    monkeypatch.setattr(settings, "resume_parser_type", "rule_based")
    parse_profile._shared_parser.cache_clear()
    yield
    parse_profile._shared_parser.cache_clear()
