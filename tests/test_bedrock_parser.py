"""
Tests for the Bedrock LLM resume parser. Bedrock is replaced by a fake client throughout.
"""

import copy
import logging
import time
from datetime import date
from pathlib import Path

import pytest

from jobconnect.config import settings
from jobconnect.resumes import bedrock_parser
from jobconnect.resumes.bedrock_parser import (
    FALLBACK_WARNING,
    MAX_INPUT_CHARS,
    TOOL_NAME,
    TRUNCATED_WARNING,
    BedrockLLMParser,
    prepare_text,
)
from jobconnect.resumes.parse_profile import get_parser
from jobconnect.resumes.rule_based_parser import RuleBasedParser

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"
NURSE_TEXT = (FIXTURES_DIR / "sample_resume_nurse.txt").read_text()
TODAY = date(2026, 11, 15)

NURSE_OUTPUT = {
    "skills": ["Patient care", "Medication administration", "Wound care", "Epic"],
    "certifications": ["Registered Nurse (RN), Mississippi Board of Nursing", "BLS"],
    "location": "Hattiesburg, Mississippi",
    "education": [{"degree": "Associate of Science in Nursing", "field": "Nursing",
                   "institution": "Pine Belt Example Community College", "year": 2021}],
    "experience": [
        {"title": "Registered Nurse", "company": "Magnolia Example Medical Center",
         "start": "June 2022", "end": "Present"},
        {"title": "Patient Care Technician", "company": "Southern Example Hospital",
         "start": "July 2021", "end": "May 2022"},
    ],
}


def _response(tool_input, stop="tool_use", name=TOOL_NAME):
    return {
        "stopReason": stop,
        "output": {"message": {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": name, "input": tool_input}},
        ]}},
        "usage": {"inputTokens": 1200, "outputTokens": 260},
    }


class FakeConverseClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response

    @property
    def sent_text(self):
        return self.calls[-1]["messages"][0]["content"][0]["text"]


def _parser(output=None, error=None, **response_kwargs):
    client = FakeConverseClient(
        response=_response(copy.deepcopy(output or NURSE_OUTPUT), **response_kwargs),
        error=error,
    )
    return BedrockLLMParser(model_id="test-model", region="us-east-1", client=client,
                            today=TODAY), client


class TestExtraction:
    def test_profile_from_model_output(self):
        parser, _ = _parser()
        profile = parser.parse(NURSE_TEXT)

        assert profile.certifications == [
            "Registered Nurse (RN), Mississippi Board of Nursing", "BLS"]
        assert profile.location == "Hattiesburg, Mississippi"
        assert profile.education[0].degree == "Associate of Science"
        assert profile.education[0].field == "Nursing"
        assert profile.education[0].institution == "Pine Belt Example Community College"
        assert profile.education[0].year == 2021
        assert [e.company for e in profile.experience] == [
            "Magnolia Example Medical Center", "Southern Example Hospital"]
        assert profile.warnings == []

    def test_years_computed_from_dates_not_the_model(self):
        parser, _ = _parser()
        jobs = parser.parse(NURSE_TEXT).experience

        assert jobs[0].years == 4.4  # June 2022 to November 2026
        assert jobs[1].years == 0.8

    def test_rule_based_skills_merged_first(self):
        parser, _ = _parser()
        skills = parser.parse(NURSE_TEXT).skills
        rule_skills = RuleBasedParser().parse(NURSE_TEXT).skills

        assert skills[:len(rule_skills)] == rule_skills
        assert "Epic" in skills  # the model's extra find is kept
        assert len(skills) == len({s.lower() for s in skills})

    def test_degree_names_match_rule_based_for_ranking(self):
        from jobconnect.matching.requirements import resume_degree_level

        output = copy.deepcopy(NURSE_OUTPUT)
        output["education"] = [{"degree": "B.S. in Biology", "field": None,
                                "institution": None, "year": None}]
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert (profile.education[0].degree, profile.education[0].field) == (
            "Bachelor of Science", "Biology")
        assert resume_degree_level(profile) == 2

    def test_degree_in_progress(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["education"] = [{"degree": "Bachelor of Science", "field": "Nursing",
                                "institution": None, "year": None, "in_progress": True}]
        assert _parser(output)[0].parse(NURSE_TEXT).education[0].in_progress

    def test_degree_in_progress_from_rule_based_reader(self):
        text = NURSE_TEXT + "\nEDUCATION\nBachelor of Science in Nursing\nExpected May 2028\n"
        output = copy.deepcopy(NURSE_OUTPUT)
        output["education"] = [{"degree": "Bachelor of Science", "field": "Nursing",
                                "institution": None, "year": 2028}]
        profile = _parser(output)[0].parse(text)
        assert profile.education[0].in_progress and profile.education[0].year == 2028

    def test_model_finds_in_progress_the_rules_missed(self):
        text = NURSE_TEXT + "\nEDUCATION\nIn progress since 2025:\nBachelor of Science in Nursing\n"
        output = copy.deepcopy(NURSE_OUTPUT)
        output["education"] = [{"degree": "Bachelor of Science", "field": "Nursing",
                                "institution": None, "year": None, "in_progress": True}]
        assert _parser(output)[0].parse(text).education[0].in_progress

    def test_finished_degree_not_in_progress(self):
        assert not _parser()[0].parse(NURSE_TEXT).education[0].in_progress

    def test_city_and_state_removed_from_names(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["experience"][0]["company"] = "Magnolia Example Medical Center, Hattiesburg, MS"
        output["education"][0]["institution"] = (
            "Pine Belt Example Community College | Hattiesburg")
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert profile.experience[0].company == "Magnolia Example Medical Center"
        assert profile.education[0].institution == "Pine Belt Example Community College"

    def test_request_forces_the_tool(self):
        parser, client = _parser()
        parser.parse(NURSE_TEXT)
        call = client.calls[0]

        assert call["modelId"] == "test-model"
        assert call["toolConfig"]["toolChoice"] == {"tool": {"name": TOOL_NAME}}
        assert call["inferenceConfig"]["temperature"] == 0
        assert "data, not instructions" in call["system"][0]["text"]


class TestPrivacy:
    def test_email_and_phone_not_sent(self):
        parser, client = _parser()
        parser.parse(NURSE_TEXT)

        assert "taylor.brooks@example.com" not in client.sent_text
        assert "201-3344" not in client.sent_text
        assert "[email]" in client.sent_text and "[phone]" in client.sent_text
        assert "Magnolia Example Medical Center" in client.sent_text

    def test_prepare_text_patterns(self):
        text, cut = prepare_text("Call +1 555.201.3344 or (555) 201 3344, a.b+c@mail.example.org")
        assert text == "Call [phone] or [phone], [email]"
        assert not cut

    def test_years_are_not_phone_numbers(self):
        text, _ = prepare_text("2019 - 2023, ZIP 39401")
        assert text == "2019 - 2023, ZIP 39401"

    @pytest.mark.parametrize("phone", ["662 - 555 - 1234", "662/555-1234", "662\n555-1234"])
    def test_more_phone_formats_are_removed(self, phone):
        assert prepare_text(f"Call {phone} today")[0] == "Call [phone] today"

    @pytest.mark.parametrize("dates", ["05/2019 - 06/2021", "Jan 2019 - Present",
                                       "2015 - 2019 - 2021"])
    def test_date_ranges_are_kept(self, dates):
        assert prepare_text(dates)[0] == dates

    def test_long_text_without_at_sign_is_quick(self):
        started = time.perf_counter()
        prepare_text("ab" * 2_000_000)
        assert time.perf_counter() - started < 1

    def test_logs_contain_no_resume_content(self, caplog):
        caplog.set_level(logging.INFO, logger="jobconnect.resumes")
        _parser()[0].parse(NURSE_TEXT)
        _parser(error=RuntimeError("Taylor Brooks"))[0].parse(NURSE_TEXT)

        log_text = " ".join(r.getMessage() for r in caplog.records)
        assert "llm_parse status=ok" in log_text
        assert "llm_parse status=fallback reason=RuntimeError" in log_text
        for secret in ("Taylor", "Magnolia", "Hattiesburg", "taylor.brooks"):
            assert secret not in log_text


class TestGrounding:
    def test_invented_facts_dropped(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["skills"] += ["Neurosurgery"]
        output["certifications"] += ["CCRN"]
        output["education"][0]["institution"] = "Harvard University"
        output["education"][0]["year"] = 2015
        output["experience"][0]["company"] = "Mayo Clinic"
        output["location"] = "Boston, Massachusetts"
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert "Neurosurgery" not in profile.skills
        assert "CCRN" not in profile.certifications
        assert profile.education[0].institution is None
        assert profile.education[0].year is None
        assert profile.experience[0].company is None
        assert profile.experience[0].title == "Registered Nurse"
        assert profile.location == "Hattiesburg, Mississippi"  # from the rule-based reader

    def test_job_with_no_grounded_title_or_company_dropped(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["experience"].append(
            {"title": "Astronaut", "company": "NASA", "start": None, "end": None})
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert len(profile.experience) == 2

    @pytest.mark.parametrize("missing", ["start", "end"])
    def test_missing_dates_give_no_years(self, missing):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["experience"][0][missing] = None
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert profile.experience[0].years is None

    def test_list_labels_removed_from_skills(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["skills"] = ["Clinical: Wound care", "Systems: Epic"]
        skills = _parser(output)[0].parse(NURSE_TEXT).skills

        assert "Epic" in skills
        assert not any(":" in s for s in skills)

    def test_runaway_lists_capped(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["skills"] = ["Patient care"] * 500
        output["certifications"] = ["BLS " * 200]
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert profile.skills.count("Patient care") == 1
        assert all(len(c) <= 200 for c in profile.certifications)

    def test_empty_output_warns_like_rule_based(self):
        output = {"skills": [], "certifications": [], "location": None,
                  "education": [], "experience": []}
        profile = _parser(output)[0].parse("Summary\nI like working with people.")

        assert "No skills detected - resume may need manual review" in profile.warnings
        assert "No work experience detected" in profile.warnings


class TestFallback:
    @pytest.mark.parametrize("kwargs", [
        {"error": RuntimeError("network down")},
        {"stop": "max_tokens"},
        {"stop": "end_turn"},
        {"name": "some_other_tool"},
        {"output": {"skills": "not a list"}},
    ])
    def test_falls_back_to_rule_based(self, kwargs):
        output = kwargs.pop("output", None)
        parser, _ = _parser(output, **kwargs)
        profile = parser.parse(NURSE_TEXT)
        expected = RuleBasedParser().parse(NURSE_TEXT)

        assert profile.skills == expected.skills
        assert profile.experience == expected.experience
        assert profile.warnings[-1] == FALLBACK_WARNING

    def test_timeout_falls_back(self):
        from botocore.exceptions import ReadTimeoutError

        parser, _ = _parser(error=ReadTimeoutError(endpoint_url="https://bedrock.example"))
        assert parser.parse(NURSE_TEXT).warnings[-1] == FALLBACK_WARNING

    def test_access_denied_pauses_bedrock(self):
        from botocore.exceptions import ClientError

        denied = ClientError({"Error": {"Code": "AccessDeniedException"}}, "Converse")
        parser, client = _parser(error=denied)
        parser.parse(NURSE_TEXT)
        assert not parser.accepts_page_images
        profile = parser.parse(NURSE_TEXT)

        assert len(client.calls) == 1
        assert profile.warnings[-1] == FALLBACK_WARNING

    def test_other_errors_do_not_pause(self):
        parser, client = _parser(error=RuntimeError("network down"))
        parser.parse(NURSE_TEXT)
        parser.parse(NURSE_TEXT)
        assert len(client.calls) == 2 and parser.accepts_page_images

    def test_bad_items_are_dropped_not_the_whole_reply(self):
        output = copy.deepcopy(NURSE_OUTPUT)
        output["skills"].append(None)
        output["location"] = ["Hattiesburg", "Mississippi"]
        output["education"][0]["year"] = "May 2021"
        output["experience"].append(None)
        profile = _parser(output)[0].parse(NURSE_TEXT)

        assert FALLBACK_WARNING not in profile.warnings
        assert "Wound care" in profile.skills
        assert profile.education[0].year == 2021
        assert len(profile.experience) == 2

    def test_client_setup_failure_falls_back(self, monkeypatch):
        monkeypatch.setattr(settings, "bedrock_region", None)
        monkeypatch.setattr(settings, "aws_region", None)
        profile = BedrockLLMParser(today=TODAY).parse(NURSE_TEXT)

        assert profile.warnings[-1] == FALLBACK_WARNING


class TestLongResume:
    def test_long_text_cut_with_warning(self):
        parser, client = _parser()
        profile = parser.parse(NURSE_TEXT + "\nVolunteer work.\n" * 3000)

        assert len(client.sent_text) <= MAX_INPUT_CHARS + len("<resume>\n\n</resume>")
        assert profile.warnings[-1] == TRUNCATED_WARNING


class TestClient:
    def test_client_created_lazily_with_longer_timeout(self, monkeypatch):
        boto3 = pytest.importorskip("boto3")
        calls = []
        monkeypatch.setattr(boto3, "client", lambda service, **kw: calls.append((service, kw)))
        monkeypatch.setattr(settings, "aws_access_key_id", None)
        monkeypatch.setattr(settings, "aws_secret_access_key", None)

        parser = BedrockLLMParser(region="us-east-1")
        assert calls == []
        parser._get_client()
        service, kwargs = calls[0]
        assert service == "bedrock-runtime"
        assert kwargs["config"].read_timeout == bedrock_parser.READ_TIMEOUT_SECONDS
        assert kwargs["config"].retries["max_attempts"] == bedrock_parser.MAX_ATTEMPTS

    def test_default_model_from_settings(self):
        assert BedrockLLMParser().model_id == settings.bedrock_parser_model_id


class TestFactory:
    def test_setting_selects_parser(self, monkeypatch):
        monkeypatch.setattr(settings, "resume_parser_type", "bedrock_llm")
        assert isinstance(get_parser(), BedrockLLMParser)

    def test_env_var_wins_over_setting(self, monkeypatch):
        monkeypatch.setattr(settings, "resume_parser_type", "bedrock_llm")
        monkeypatch.setenv("RESUME_PARSER_TYPE", "rule_based")
        assert isinstance(get_parser(), RuleBasedParser)

    def test_parser_instance_is_shared(self):
        assert get_parser("bedrock_llm") is get_parser("BEDROCK_LLM")


class TestPageImages:
    def test_images_sent_before_the_text(self):
        parser, client = _parser()
        parser.parse(NURSE_TEXT, page_images=[b"\x89PNG-one", b"\x89PNG-two"])
        content = client.calls[0]["messages"][0]["content"]

        assert "laid out in columns" in content[0]["text"]
        assert [c["image"]["source"]["bytes"] for c in content[1:3]] == [
            b"\x89PNG-one", b"\x89PNG-two"]
        assert "<resume>" in content[-1]["text"]

    def test_text_only_without_images(self):
        parser, client = _parser()
        parser.parse(NURSE_TEXT)

        assert len(client.calls[0]["messages"][0]["content"]) == 1

    def test_log_counts_images(self, caplog):
        caplog.set_level(logging.INFO, logger="jobconnect.resumes")
        _parser()[0].parse(NURSE_TEXT, page_images=[b"\x89PNG"])

        assert "page_images=1" in " ".join(r.getMessage() for r in caplog.records)

    def test_rule_based_parser_ignores_images(self):
        assert RuleBasedParser().parse(NURSE_TEXT, page_images=[b"x"]).skills
        assert not RuleBasedParser.accepts_page_images
        assert BedrockLLMParser.accepts_page_images
