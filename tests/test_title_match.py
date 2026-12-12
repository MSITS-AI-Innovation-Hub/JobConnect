"""Tests for comparing posting titles with resume job titles."""

import pytest

from jobconnect.matching import title_match
from jobconnect.matching.rank import TITLE_NOTE_MIN, title_note
from jobconnect.matching.title_match import TitleMatch, TitleMatcher


@pytest.fixture(autouse=True)
def fixed_weights(monkeypatch):
    weights = {"nurse": 3.0, "registered": 2.0, "assistant": 1.0, "medical": 1.5,
               "data": 1.5, "analyst": 2.0, "truck": 3.0, "driver": 2.0}
    monkeypatch.setattr(title_match, "_word_weights", lambda: (weights, 4.0))


def test_same_title_is_one():
    assert TitleMatcher(["Registered Nurse"]).match("Registered Nurse").score == 1.0


def test_rare_shared_words_count_more():
    matcher = TitleMatcher(["Registered Nurse"])
    nurse = matcher.match("Nurse").score
    assistant = TitleMatcher(["Medical Assistant"]).match("Assistant").score
    assert nurse > assistant > 0


def test_best_resume_title_wins_and_is_named():
    matcher = TitleMatcher(["Warehouse Associate", "Truck Driver"])
    result = matcher.match("Truck Driver - Regional")
    assert result.resume_title == "Truck Driver"
    assert 0.5 < result.score < 1.0  # "regional" is an extra word


def test_older_roles_count_less():
    matcher = TitleMatcher(["Registered Nurse", "Medical Assistant"])
    assert matcher.match("Registered Nurse").score == 1.0
    assert matcher.match("Medical Assistant").score == 0.85
    assert matcher.match("Medical Assistant").resume_title == "Medical Assistant"


def test_no_shared_word():
    assert TitleMatcher(["Data Analyst"]).match("Truck Driver") == TitleMatch(0.0, None)


def test_level_words_are_ignored():
    assert TitleMatcher(["Data Analyst"]).match("Senior Data Analyst II").score == 1.0


def test_resume_without_titles():
    matcher = TitleMatcher([])
    assert not matcher
    assert matcher.match("Data Analyst") is None


def test_note_only_for_close_titles():
    assert title_note(TitleMatch(1.0, "Truck Driver")) == (
        "The job title is close to a role in your resume, Truck Driver.")
    assert title_note(TitleMatch(TITLE_NOTE_MIN - 0.01, "Truck Driver")) is None
    assert title_note(None) is None
