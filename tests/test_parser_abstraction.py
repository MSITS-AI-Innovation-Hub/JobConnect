"""
Tests for resume parser abstraction and factory.
"""

from pathlib import Path

import pytest

from jobconnect.resumes.bedrock_parser import BedrockLLMParser
from jobconnect.resumes.parse_profile import get_parser, parse_resume
from jobconnect.resumes.parser_interface import ResumeParser
from jobconnect.resumes.rule_based_parser import RuleBasedParser

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


class TestParserFactory:
    """Test parser factory and configuration."""

    def test_get_parser_default_returns_rule_based(self):
        """Test that default parser is rule-based."""
        parser = get_parser()

        assert isinstance(parser, RuleBasedParser)
        assert parser.parser_type == "rule_based"

    def test_get_parser_explicit_rule_based(self):
        """Test explicit rule-based parser selection."""
        parser = get_parser("rule_based")

        assert isinstance(parser, RuleBasedParser)
        assert parser.parser_type == "rule_based"

    def test_get_parser_explicit_bedrock(self):
        """Test explicit bedrock parser selection."""
        parser = get_parser("bedrock_llm")

        assert isinstance(parser, BedrockLLMParser)
        assert parser.parser_type == "bedrock_llm"

    def test_get_parser_case_insensitive(self):
        """Test that parser type is case insensitive."""
        parser1 = get_parser("RULE_BASED")
        parser2 = get_parser("Rule_Based")

        assert isinstance(parser1, RuleBasedParser)
        assert isinstance(parser2, RuleBasedParser)

    def test_get_parser_invalid_type_raises_error(self):
        """Test that invalid parser type raises ValueError."""
        with pytest.raises(ValueError) as exc_info:
            get_parser("invalid_parser")

        assert "Invalid parser type" in str(exc_info.value)
        assert "invalid_parser" in str(exc_info.value)

    def test_get_parser_from_env_var(self, monkeypatch):
        """Test parser selection from environment variable."""
        monkeypatch.setenv("RESUME_PARSER_TYPE", "rule_based")
        parser = get_parser()

        assert isinstance(parser, RuleBasedParser)


class TestParserInterface:
    """Test that parsers implement the interface correctly."""

    def test_rule_based_parser_implements_interface(self):
        """Test RuleBasedParser implements ResumeParser."""
        parser = RuleBasedParser()

        assert isinstance(parser, ResumeParser)
        assert hasattr(parser, "parse")
        assert hasattr(parser, "parser_type")

    def test_bedrock_parser_implements_interface(self):
        """Test BedrockLLMParser implements ResumeParser."""
        parser = BedrockLLMParser()

        assert isinstance(parser, ResumeParser)
        assert hasattr(parser, "parse")
        assert hasattr(parser, "parser_type")


class TestRuleBasedParser:
    """Test RuleBasedParser functionality."""

    def test_rule_based_parser_works(self):
        """Test that RuleBasedParser successfully parses resume."""
        parser = RuleBasedParser()

        text = """
        JOHN DOE
        Skills: Python, SQL, JavaScript

        EDUCATION
        Bachelor of Science in Computer Science
        """

        profile = parser.parse(text)

        assert len(profile.skills) > 0
        assert "Python" in profile.skills
        assert len(profile.education) > 0

    def test_rule_based_parser_type(self):
        """Test RuleBasedParser type identifier."""
        parser = RuleBasedParser()

        assert parser.parser_type == "rule_based"


class TestBedrockParser:
    """BedrockLLMParser basics (behavior is covered in test_bedrock_parser.py)."""

    def test_bedrock_parser_type(self):
        """Test BedrockLLMParser type identifier."""
        parser = BedrockLLMParser()

        assert parser.parser_type == "bedrock_llm"

    def test_bedrock_parser_initialization(self):
        """Test BedrockLLMParser can be initialized with parameters."""
        parser = BedrockLLMParser(
            model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
            region="us-west-2"
        )

        assert parser.model_id == "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
        assert parser.region == "us-west-2"


class TestBackwardCompatibility:
    """Test that parse_resume maintains backward compatibility."""

    def test_parse_resume_without_parser_type(self):
        """Test parse_resume works without specifying parser_type."""
        text = """
        Skills: Python, SQL
        """

        profile = parse_resume(text)

        assert profile is not None
        assert len(profile.skills) >= 2

    def test_parse_resume_with_explicit_parser_type(self):
        """Test parse_resume works with explicit parser_type."""
        text = """
        Skills: Python, SQL
        """

        profile = parse_resume(text, parser_type="rule_based")

        assert profile is not None
        assert len(profile.skills) >= 2

    def test_parse_resume_with_sample_fixture(self):
        """Test parse_resume with actual sample fixture."""
        from jobconnect.resumes.extract_text import extract_text

        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text(txt_file)
        text = result["extracted_text"]

        profile = parse_resume(text)

        assert len(profile.skills) > 0
        assert len(profile.education) > 0
        assert profile.location is not None


class TestParserSwitching:
    """Test switching between parsers."""

    def test_can_switch_parser_types(self):
        """Test that we can switch between parser types."""
        text = "Skills: Python"

        # Use rule-based
        profile1 = parse_resume(text, parser_type="rule_based")
        assert profile1 is not None

        # The Bedrock parser is selected by name (not called here: no network in tests)
        assert isinstance(get_parser("bedrock_llm"), BedrockLLMParser)

    def test_parser_type_persists_across_calls(self):
        """Test that parser type doesn't leak across calls."""
        text = "Skills: Python"

        # First call with rule-based
        profile1 = parse_resume(text, parser_type="rule_based")

        # Second call with default (should still be rule-based)
        profile2 = parse_resume(text)

        # Both should work
        assert profile1 is not None
        assert profile2 is not None
