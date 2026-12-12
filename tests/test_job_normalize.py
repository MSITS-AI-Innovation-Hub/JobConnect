"""
Tests for cleaning raw job records.
"""

from datetime import datetime, timezone

import pytest

from jobconnect.jobs.normalize import (
    InvalidJobRecordError,
    clean_text,
    clean_url,
    normalize_record,
    parse_datetime,
)


def _raw(**overrides):
    record = {
        "source_job_id": "EX-1",
        "title": "Data Analyst",
        "company": "Example Co",
        "location": "Jackson, MS",
        "description": "Analyze data.",
        "apply_url": "https://jobs.example.org/EX-1",
    }
    record.update(overrides)
    return record


class TestCleanText:
    def test_strips_html_and_entities(self):
        html = (
            "<p>Analyze&nbsp;data &amp; build <b>reports</b>.</p>"
            "<ul><li>SQL</li><li>Python</li></ul>"
        )
        assert clean_text(html) == "Analyze data & build reports.\nSQL\nPython"

    def test_collapses_whitespace(self):
        assert clean_text("  Senior   Data\tAnalyst \n\n ") == "Senior Data Analyst"

    def test_single_line(self):
        assert clean_text("Data\nAnalyst", multiline=False) == "Data Analyst"

    @pytest.mark.parametrize("value", [None, "", "   ", "<p> </p>"])
    def test_empty_becomes_none(self, value):
        assert clean_text(value) is None

    def test_text_with_angle_brackets_but_no_tags(self):
        assert clean_text("Salary > $40,000") == "Salary > $40,000"


class TestDates:
    def test_z_suffix(self):
        assert parse_datetime("2026-11-01T08:00:00Z") == datetime(
            2026, 11, 1, 8, tzinfo=timezone.utc
        )

    def test_offset_converted_to_utc(self):
        assert parse_datetime("2026-11-01T08:00:00-06:00").hour == 14

    def test_naive_and_date_only_assumed_utc(self):
        assert parse_datetime("2026-11-01").tzinfo == timezone.utc
        assert parse_datetime(datetime(2026, 11, 1)).tzinfo == timezone.utc

    @pytest.mark.parametrize("value", [None, "", "next week", "11/01/2026"])
    def test_unusable_dates_become_none(self, value):
        assert parse_datetime(value) is None


class TestUrls:
    def test_keeps_https(self):
        assert clean_url(" https://jobs.example.org/1 ") == "https://jobs.example.org/1"

    @pytest.mark.parametrize(
        "value", ["javascript:alert(1)", "ftp://example.org/x", "/relative/path", "not a url"]
    )
    def test_rejects_non_http(self, value):
        assert clean_url(value) is None


class TestNormalizeRecord:
    def test_valid_record(self):
        record = normalize_record(_raw(), "fixture")

        assert record.source == "fixture"
        assert record.source_job_id == "EX-1"
        assert record.title == "Data Analyst"

    @pytest.mark.parametrize("raw, expected", [
        ("Remote - US", "remote"), ("Telework", "remote"), ("100% Remote", "remote"),
        ("Hybrid Remote", "hybrid"), ("In person", "on-site"), ("Unknown", None),
    ])
    def test_remote_type_phrases(self, raw, expected):
        assert normalize_record(_raw(remote_type=raw), "fixture").remote_type == expected

    @pytest.mark.parametrize("raw, expected", [("false", False), ("true", True), (False, False),
                                               ("no", False), (1, True)])
    def test_synthetic_flag_strings(self, raw, expected):
        assert normalize_record(_raw(is_synthetic=raw), "fixture").is_synthetic is expected

    def test_missing_id_rejected(self):
        with pytest.raises(InvalidJobRecordError):
            normalize_record(_raw(source_job_id="  "), "fixture")

    def test_missing_title_rejected(self):
        with pytest.raises(InvalidJobRecordError):
            normalize_record(_raw(title=None), "fixture")

    def test_non_dict_rejected(self):
        with pytest.raises(InvalidJobRecordError):
            normalize_record(["not", "a", "record"], "fixture")

    def test_bad_source_name(self):
        with pytest.raises(ValueError):
            normalize_record(_raw(), "Bad Source")

    @pytest.mark.parametrize(
        "raw_value, expected",
        [("Full Time", "full-time"), ("full_time", "full-time"), ("PART-TIME", "part-time"),
         ("Temp", "temporary"), ("full-or-part-time", "full-or-part-time"), ("gig", None)],
    )
    def test_employment_type_vocabulary(self, raw_value, expected):
        record = normalize_record(_raw(employment_type=raw_value), "fixture")
        assert record.employment_type == expected

    @pytest.mark.parametrize(
        "raw_value, expected",
        [("Onsite", "on-site"), ("Remote", "remote"), ("Hybrid", "hybrid"), ("sometimes", None)],
    )
    def test_remote_type_vocabulary(self, raw_value, expected):
        assert normalize_record(_raw(remote_type=raw_value), "fixture").remote_type == expected

    @pytest.mark.parametrize(
        "raw_value, expected",
        [("15-2051.00", "15-2051.00"), ("15-2051.01", "15-2051.01"), ("15-2051", "15-2051"),
         ("152051", None), ("Data Scientists", None), (None, None)],
    )
    def test_soc_code_kept_as_given_or_dropped(self, raw_value, expected):
        """Codes are validated by format only and never converted to .00."""
        assert normalize_record(_raw(soc_code=raw_value), "fixture").soc_code == expected

    def test_status_lowercased(self):
        assert normalize_record(_raw(status=" Closed "), "fixture").source_status == "closed"

    def test_hash_ignores_formatting_noise(self):
        a = normalize_record(_raw(description="<p>Analyze   data.</p>"), "fixture")
        b = normalize_record(_raw(description="Analyze data."), "fixture")

        assert a.content_hash() == b.content_hash()

    def test_hash_changes_with_content(self):
        a = normalize_record(_raw(), "fixture")
        b = normalize_record(_raw(description="Analyze data and build dashboards."), "fixture")

        assert a.content_hash() != b.content_hash()
