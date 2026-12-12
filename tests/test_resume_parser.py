"""
Unit tests for resume parsing functionality.
"""

import io
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from jobconnect.resumes import parse_profile as parse_profile_module
from jobconnect.resumes.extract_text import (
    EmptyFileError,
    UnsupportedFileTypeError,
    extract_text,
    extract_text_from_txt,
)
from jobconnect.resumes.parse_profile import (
    extract_certifications,
    extract_education,
    extract_email,
    extract_experience,
    extract_location,
    extract_phone,
    extract_skills,
    parse_resume,
)

# Test fixtures directory
FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


class TestTextExtraction:
    """Tests for text extraction from different file formats."""

    def test_extract_from_txt_file(self):
        """Test extracting text from TXT file."""
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text_from_txt(txt_file)

        assert "extracted_text" in result
        assert len(result["extracted_text"]) > 0
        assert "JANE DOE" in result["extracted_text"]
        assert "Python" in result["extracted_text"]
        assert result["line_count"] > 0

    def test_extract_from_txt_bytesio(self):
        """Test extracting text from BytesIO object."""
        txt_content = b"Test Resume\nPython Developer\nSkills: Python, SQL"
        bytesio = io.BytesIO(txt_content)

        result = extract_text_from_txt(bytesio)
        assert "Test Resume" in result["extracted_text"]
        assert "Python Developer" in result["extracted_text"]

    def test_extract_empty_file_error(self):
        """Test that empty file raises EmptyFileError."""
        empty_bytesio = io.BytesIO(b"")
        with pytest.raises(EmptyFileError):
            extract_text_from_txt(empty_bytesio)

    def test_unsupported_file_type(self):
        """Test that unsupported file type raises error."""
        with pytest.raises(UnsupportedFileTypeError):
            extract_text(FIXTURES_DIR / "sample_resume.txt", file_type="xyz")

    def test_extract_text_auto_detect(self):
        """Test auto-detection of file type from extension."""
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text(txt_file)

        assert "extracted_text" in result
        assert len(result["extracted_text"]) > 0


class TestContactExtraction:
    """Tests for extracting contact information."""

    def test_extract_email(self):
        """Test email extraction."""
        text = "Contact me at jane.doe@email.com for more info"
        email = extract_email(text)
        assert email == "jane.doe@email.com"

    def test_extract_email_not_found(self):
        """Test email extraction when no email present."""
        text = "No email here"
        email = extract_email(text)
        assert email is None

    def test_extract_phone(self):
        """Test phone number extraction."""
        text = "Call me at (555) 123-4567"
        phone = extract_phone(text)
        assert phone is not None
        assert "555" in phone

    def test_extract_location(self):
        """Test location extraction."""
        text = "JOHN SMITH\nEmail: john@test.com\nJackson, Mississippi"
        location = extract_location(text)
        assert location is not None
        assert "Jackson" in location


class TestLongInput:
    def test_one_huge_line_is_quick(self):
        import time

        started = time.perf_counter()
        assert extract_location("Ab " * 40_000) is None
        assert time.perf_counter() - started < 1


class TestSkillsExtraction:
    """Tests for skills extraction."""

    def test_extract_common_skills(self):
        """Test extraction of common technical skills."""
        text = "Skills: Python, SQL, JavaScript, React, Docker, AWS"
        skills = extract_skills(text)

        assert "Python" in skills
        assert "Sql" in skills or "SQL" in skills  # Case-insensitive check
        assert "Javascript" in skills or "JavaScript" in skills
        assert len(skills) > 0

    def test_extract_skills_from_paragraph(self):
        """Test skill extraction from paragraph text."""
        text = """
        I am proficient in Python and have experience with pandas and NumPy.
        I also work with SQL databases and have deployed applications to AWS.
        """
        skills = extract_skills(text)

        assert "Python" in skills
        assert "Sql" in skills or "SQL" in skills
        assert len(skills) >= 3

    def test_no_skills_found(self):
        """Test when no technical skills are found."""
        text = "I am a great communicator with strong leadership abilities."
        skills = extract_skills(text)

        # Should return empty list or very few skills
        assert isinstance(skills, list)

    def test_case_insensitive_matching_with_unicode_capitals(self):
        """The fast substring check must not hide matches the regex would find."""
        assert "Inventory management" in extract_skills("\u0130NVENTORY MANAGEMENT")
        assert "Kubernetes" in extract_skills("\u212aUBERNETES")  # Kelvin sign

    def test_symbols_and_ambiguous_skills(self):
        skills = extract_skills("Tools: C++, C#, Excel, Go\nI go the extra mile.")
        assert {"C++", "C#", "Excel", "Go"} <= set(skills)
        assert extract_skills("I go the extra mile and excel at work.") == []


class TestEducationExtraction:
    """Tests for education extraction."""

    def test_extract_bachelor_degree(self):
        """Test extraction of Bachelor's degree."""
        text = "Bachelor of Science in Computer Science, Mississippi State University"
        education = extract_education(text)

        assert len(education) > 0
        assert any("Bachelor" in edu.degree for edu in education)
        assert any("Computer" in edu.field for edu in education)

    def test_extract_master_degree(self):
        """Test extraction of Master's degree."""
        text = "Master of Science in Data Science, University of Mississippi"
        education = extract_education(text)

        assert len(education) > 0
        assert any("Master" in edu.degree for edu in education)

    def test_extract_multiple_degrees(self):
        """Test extraction of multiple degrees."""
        text = """
        EDUCATION
        Master of Science in Computer Science, 2022
        Bachelor of Science in Mathematics, 2020
        """
        education = extract_education(text)

        assert len(education) >= 1  # Should find at least one


class TestDegreeDates:
    """A degree's year, and whether it is still in progress (invented resumes)."""

    @pytest.mark.parametrize("text", [
        "EDUCATION\nExample State University\nB.S. in Computer Science; GPA 3.9\nExpected May 2028",
        "EDUCATION\nBachelor of Science in Biology, Example College (anticipated 2027)",
        "EDUCATION\nMaster of Science in Statistics, Example University, 2025 - Present",
        "EDUCATION\nBachelor of Arts in History - In progress",
    ])
    def test_in_progress(self, text):
        (entry,) = extract_education(text)
        assert entry.in_progress

    def test_future_year_alone_is_in_progress(self):
        with patch.object(parse_profile_module, "date", _Today):
            (entry,) = extract_education("EDUCATION\nBachelor of Science in Nursing, 2029")
        assert entry.in_progress and entry.year == 2029

    def test_expected_year_already_past_is_finished(self):
        with patch.object(parse_profile_module, "date", _Today):
            (entry,) = extract_education(
                "EDUCATION\nBS : Occupational Safety, 2016 Example University\n"
                "Expected Graduation: June, 2016")
        assert not entry.in_progress

    def test_job_dates_do_not_count_without_an_education_heading(self):
        education = extract_education(
            "Example Clinic, Nurse, 2021 - Present\nBachelor of Science in Nursing, 2019")
        assert not any(e.in_progress for e in education)

    def test_finished_degree(self):
        (entry,) = extract_education(
            "EDUCATION\nBachelor of Science in Nursing, Example University, May 2019")
        assert not entry.in_progress and entry.year == 2019

    def test_each_degree_reads_its_own_dates(self):
        education = extract_education(
            "EDUCATION\nMaster of Science in Data Science, Expected 2027\n"
            "Bachelor of Science in Mathematics, 2020\n")
        by_degree = {e.degree: e for e in education}
        assert by_degree["Master of Science"].in_progress
        assert not by_degree["Bachelor of Science"].in_progress
        assert by_degree["Bachelor of Science"].year == 2020

    def test_coursework_is_not_a_date(self):
        (entry,) = extract_education(
            "EDUCATION\nBachelor of Science in Physics, 2018\n"
            "Relevant coursework: Current Topics in Physics")
        assert not entry.in_progress


class _Today(date):
    @classmethod
    def today(cls):
        return date(2026, 11, 19)


class TestExperienceExtraction:
    """Tests for work experience extraction."""

    def test_extract_job_titles(self):
        """Test extraction of job titles."""
        text = """
        WORK EXPERIENCE
        Data Analyst
        ABC Corporation, 2021-Present

        Data Intern
        XYZ Company, 2020-2021
        """
        experience = extract_experience(text)

        assert len(experience) > 0
        assert any("Analyst" in exp.title for exp in experience)

    def test_no_experience_section(self):
        """Test when no experience section exists."""
        text = "Just my name and email"
        experience = extract_experience(text)

        assert isinstance(experience, list)
        assert len(experience) == 0


class TestCertificationsExtraction:
    """Tests for certifications extraction."""

    def test_extract_certifications(self):
        """Test extraction of certifications."""
        text = """
        CERTIFICATIONS
        - AWS Certified Solutions Architect
        - Google Data Analytics Certificate
        - PMP Certification
        """
        certs = extract_certifications(text)

        assert len(certs) > 0
        assert any("AWS" in cert or "Google" in cert for cert in certs)


class TestFullResumeParser:
    """Integration tests for complete resume parsing."""

    def test_parse_sample_resume(self):
        """Test parsing the full sample resume."""
        # Read sample resume
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        extraction_result = extract_text(txt_file)
        text = extraction_result["extracted_text"]

        # Parse resume
        profile = parse_resume(text)

        # Verify skills
        assert len(profile.skills) > 0
        assert any("Python" in skill for skill in profile.skills)

        # Verify education
        assert len(profile.education) > 0

        # Verify experience
        assert len(profile.experience) > 0

        # Verify location
        assert profile.location is not None
        assert "Mississippi" in profile.location or "Jackson" in profile.location

    def test_parse_software_engineer_resume(self):
        """Test parsing software engineer resume."""
        txt_file = FIXTURES_DIR / "sample_resume_software_engineer.txt"
        extraction_result = extract_text(txt_file)
        text = extraction_result["extracted_text"]

        profile = parse_resume(text)

        # Verify software engineering skills
        assert len(profile.skills) > 0
        assert any("Python" in skill for skill in profile.skills)
        assert any("Javascript" in skill or "JavaScript" in skill for skill in profile.skills)

        # Verify experience with engineer role
        assert len(profile.experience) > 0
        assert any("Engineer" in exp.title for exp in profile.experience)

    def test_parse_minimal_resume(self):
        """Test parsing resume with minimal information."""
        text = "John Doe\nSkills: Python"
        profile = parse_resume(text)

        # Should still return a valid profile
        assert isinstance(profile.skills, list)
        assert isinstance(profile.warnings, list)
        # Should have warnings about missing information
        assert len(profile.warnings) > 0

    def test_parse_empty_resume(self):
        """Test parsing very short/empty resume."""
        text = "Name"
        profile = parse_resume(text)

        # Should return profile with warnings
        assert isinstance(profile, object)
        assert len(profile.warnings) > 0


class TestDocxAndTextDecoding:
    def test_docx_table_stays_under_its_heading(self):
        from docx import Document

        doc = Document()
        doc.add_paragraph("EXPERIENCE")
        table = doc.add_table(rows=1, cols=3)
        for cell, text in zip(table.rows[0].cells,
                              ["Registered Nurse", "Example Hospital", "Jan 2019 - Present"]):
            cell.text = text
        doc.add_paragraph("EDUCATION")
        stream = io.BytesIO()
        doc.save(stream)

        text = extract_text(io.BytesIO(stream.getvalue()), "docx")["extracted_text"]
        assert text.index("Registered Nurse") < text.index("EDUCATION")

    def test_docx_merged_cell_appears_once(self):
        from docx import Document

        doc = Document()
        table = doc.add_table(rows=1, cols=3)
        merged = table.cell(0, 0).merge(table.cell(0, 2))
        merged.text = "EXPERIENCE"
        stream = io.BytesIO()
        doc.save(stream)

        text = extract_text(io.BytesIO(stream.getvalue()), "docx")["extracted_text"]
        assert text.count("EXPERIENCE") == 1

    def test_windows_1252_text(self):
        from jobconnect.resumes.extract_text import decode_text

        original = "Bachelor\u2019s degree, Jan 2019 \u2013 Present"
        assert decode_text(original.encode("cp1252")) == original

    def test_utf16_text_with_byte_order_mark(self):
        data = "Skills: Python, SQL".encode("utf-16")
        assert extract_text(io.BytesIO(data), "txt")["extracted_text"] == "Skills: Python, SQL"

