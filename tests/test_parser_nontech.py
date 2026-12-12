"""
Parser coverage for non-technical resumes (healthcare, driving, retail).
"""

from pathlib import Path

import pytest

from jobconnect.resumes.parse_profile import (
    extract_certifications,
    extract_education,
    extract_experience,
    extract_skills,
    parse_resume,
)

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


def _profile(name: str):
    return parse_resume((FIXTURES_DIR / f"sample_resume_{name}.txt").read_text())


class TestNurseResume:
    def test_titles(self):
        titles = [e.title for e in _profile("nurse").experience]
        assert titles == ["Registered Nurse", "Patient Care Technician"]

    def test_clinical_skills(self):
        skills = set(_profile("nurse").skills)
        assert {"Patient care", "Medication administration", "Vital signs", "BLS"} <= skills

    def test_short_certification_kept(self):
        assert "BLS" in _profile("nurse").certifications

    def test_associate_degree(self):
        education = _profile("nurse").education
        assert (education[0].degree, education[0].field) == ("Associate of Science", "Nursing")


class TestTruckDriverResume:
    def test_titles(self):
        titles = [e.title for e in _profile("truck_driver").experience]
        assert titles == ["Truck Driver", "Delivery Driver", "Warehouse Associate"]

    def test_skills(self):
        skills = set(_profile("truck_driver").skills)
        assert {"CDL", "Hazmat", "Forklift", "Tractor-trailer"} <= skills

    def test_license_section_read_as_certifications(self):
        assert "Class A CDL, Mississippi, Hazmat endorsement" in _profile(
            "truck_driver"
        ).certifications


class TestRetailResume:
    def test_high_school_diploma(self):
        assert _profile("retail").education[0].degree == "High School Diploma"

    def test_skills(self):
        skills = set(_profile("retail").skills)
        assert {"Customer service", "Cash handling", "Point of sale"} <= skills


class TestVocabulary:
    @pytest.mark.parametrize(
        "text, expected",
        [
            ("Documented care in the EHR", "Electronic health records"),
            ("EPA Section 608 certified", "EPA 608"),
            ("Ability to read blueprints", "Blueprint reading"),
            ("Holds Security+ and CompTIA A+", "Security+"),
            ("Holds Security+ and CompTIA A+", "CompTIA A+"),
            ("OSHA 10 card", "OSHA 10"),
        ],
    )
    def test_canonical_names(self, text, expected):
        assert expected in extract_skills(text)

    @pytest.mark.parametrize(
        "text, wrong",
        [("Built Flask blueprints for the API", "Blueprint reading"),
         ("Handled bug triage for the team", "Triage")],
    )
    def test_tech_phrases_not_misread(self, text, wrong):
        assert wrong not in extract_skills(text)

    def test_tech_words_in_plain_lines_are_not_titles(self):
        text = (
            "EXPERIENCE\nData Analyst\nExample Co, Jackson, MS\n2021 - Present\n"
            "Migrated reports from SQL Server to PostgreSQL\nBuilt Celery worker pipelines\n"
        )
        assert [e.title for e in extract_experience(text)] == ["Data Analyst"]

    def test_ase_not_found_inside_words(self):
        assert "ASE" not in extract_skills("Based in a database team, please increase pace")

    def test_ged(self):
        assert extract_education("EDUCATION\nGED, 2019")[0].degree == "GED"

    def test_year_only_certification_line_ignored(self):
        text = "CERTIFICATIONS\n- CPR\n- 2021\n"
        assert extract_certifications(text) == ["CPR"]
