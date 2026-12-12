"""
Regression tests for parse_profile.py improvements.
"""

from datetime import date
from pathlib import Path

import pytest

from jobconnect.resumes.parse_profile import (
    extract_certifications,
    extract_education,
    extract_experience,
    extract_skills,
    find_section,
    parse_resume,
)

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


class TestSkillMatchingAccuracy:
    """Test improved skill matching to avoid false positives."""

    def test_r_language_not_matched_in_common_words(self):
        """Test that 'R' is not matched in words like 'for', 'your', 'or'."""
        text = "I am looking for your assistance or help with this project"
        skills = extract_skills(text)

        assert "R" not in skills

    def test_r_language_matched_in_skills_context(self):
        """Test that 'R' IS matched when clearly a programming language."""
        text = "Skills: Python, R, SQL, JavaScript"
        skills = extract_skills(text)

        assert "R" in skills

    def test_cplusplus_matched_correctly(self):
        """Test C++ matching."""
        text = "Proficient in C++ and Python"
        skills = extract_skills(text)

        assert "C++" in skills
        assert "Python" in skills

    def test_csharp_matched_correctly(self):
        """Test C# matching."""
        text = "Experience with C# and .NET framework"
        skills = extract_skills(text)

        assert "C#" in skills

    def test_skill_capitalization_preserved(self):
        """Test that skill names use proper capitalization."""
        text = "Skills: javascript, python, sql, aws, docker, react"
        skills = extract_skills(text)

        assert "JavaScript" in skills
        assert "Python" in skills
        assert "SQL" in skills
        assert "AWS" in skills
        assert "Docker" in skills
        assert "React" in skills

    def test_common_words_not_matched_as_skills(self):
        """Test that English words like go/excel/express are not tagged as skills."""
        text = "Ready to go the extra mile and excel in a team; express ideas clearly"
        skills = extract_skills(text)

        assert "Go" not in skills
        assert "Excel" not in skills
        assert "Express" not in skills

    def test_sentence_start_words_not_matched_as_skills(self):
        """Test that capitalized words at sentence start are not tagged as skills."""
        skills = extract_skills("Go the distance. React quickly to customer needs.")

        assert skills == []

    def test_ambiguous_skills_matched_in_lists(self):
        """Test that ambiguous skills are found in skill lists."""
        skills = extract_skills("Languages: Python, Go, Rust\n- Excel, Tableau")

        assert {"Go", "Rust", "Excel", "Python", "Tableau"} <= set(skills)

    def test_ambiguous_skills_matched_mid_sentence(self):
        """Test that properly capitalized ambiguous skills count mid-sentence."""
        skills = extract_skills("Proficiency in Excel. Built web apps with Flask and React.")

        assert "Excel" in skills
        assert "React" in skills

    def test_r_language_in_prose_and_not_initials(self):
        """Test R after a connector word, but not R&D or a middle initial."""
        assert "R" in extract_skills("Preferred: knowledge of Python or R.")
        assert "R" not in extract_skills("John R. Smith led the R&D group")


class TestDegreeRecognition:
    """Test improved degree extraction without duplicates."""

    def test_bachelor_of_science_no_duplicate(self):
        """Test Bachelor of Science doesn't create duplicate 'Science' in field."""
        text = "Bachelor of Science in Computer Science, Mississippi State University"
        education = extract_education(text)

        assert len(education) >= 1
        # Should have ONE entry for Computer Science, not duplicate
        cs_degrees = [e for e in education if "Computer" in e.field]
        assert len(cs_degrees) == 1
        assert cs_degrees[0].field == "Computer Science"
        assert cs_degrees[0].degree == "Bachelor of Science"

    def test_abbreviated_degree_normalized(self):
        """Test B.S. is normalized to Bachelor of Science."""
        text = "B.S. Computer Science"
        education = extract_education(text)

        assert len(education) == 1
        assert education[0].degree == "Bachelor of Science"
        assert education[0].field == "Computer Science"

    def test_mba_recognized_correctly(self):
        """Test MBA is recognized as MBA, not Master of Science."""
        text = "MBA from Harvard Business School"
        education = extract_education(text)

        assert len(education) == 1
        assert education[0].degree == "MBA"

    def test_duplicate_degrees_avoided(self):
        """Test that duplicate degree entries are avoided."""
        text = """
        EDUCATION
        Bachelor of Science in Computer Science
        B.S. Computer Science
        Mississippi State University
        """
        education = extract_education(text)

        # Should only have ONE entry, not two for the same degree
        cs_degrees = [e for e in education if "Computer" in e.field]
        assert len(cs_degrees) == 1

    def test_degree_type_comes_from_degree_not_field(self):
        """Test that the field of study does not change the degree type."""
        arts = extract_education("Bachelor of Arts in History, 2019")
        science = extract_education("Master of Science in Data Analytics, 2021")

        assert [(e.degree, e.field) for e in arts] == [("Bachelor of Arts", "History")]
        assert [(e.degree, e.field) for e in science] == [("Master of Science", "Data Analytics")]

    def test_spelled_out_mba_normalized(self):
        """Test that Master of Business Administration is normalized to MBA."""
        with_field = extract_education("Master of Business Administration in Finance, 2020")
        without_field = extract_education("Master of Business Administration, 2020")

        assert [(e.degree, e.field) for e in with_field] == [("MBA", "Finance")]
        assert [(e.degree, e.field) for e in without_field] == [("MBA", None)]

    def test_lowercase_words_not_read_as_degrees(self):
        """Test that words like 'as' and 'ms' in prose are not degrees."""
        assert extract_education("Worked as Data Analyst\nat ABC Corporation") == []
        assert extract_education("Served as a mentor to new hires") == []

    def test_state_codes_and_products_not_read_as_degrees(self):
        """Test that 'Jackson, MS' and 'MS Excel' are not Master of Science degrees."""
        assert extract_education("Jackson, MS Data Analyst") == []
        assert extract_education("Proficient in MS Excel, Word, and PowerPoint") == []

    def test_field_does_not_cross_lines(self):
        """Test that a field of study stops at the end of its line."""
        education = extract_education("B.S. Computer Science\nMississippi State University")

        assert education[0].field == "Computer Science"

    def test_field_ends_at_semicolon_or_dash(self):
        """Test that ';' and ' - ' end a field of study like a comma does."""
        semicolon = extract_education("B.S. in Computer Science; Minor in Statistics; GPA: 3.9")
        dash = extract_education("Bachelor of Arts in History - 2019")

        assert [(e.degree, e.field) for e in semicolon] == [
            ("Bachelor of Science", "Computer Science")
        ]
        assert [(e.degree, e.field) for e in dash] == [("Bachelor of Arts", "History")]

    def test_associate_degree_variants(self):
        """Test associate degree names are kept distinct."""
        education = extract_education("Associate of Applied Science in Nursing, 2015")

        assert education[0].degree == "Associate of Applied Science"
        assert education[0].field == "Nursing"


class TestExperienceYearsAccuracy:
    """Test that experience years are not incorrectly assigned."""

    def test_years_not_assigned_from_unrelated_text(self):
        """Test that years from elsewhere in resume don't get assigned to all jobs."""
        text = """
        SUMMARY
        Results-driven analyst with 5 years of experience in data analysis.

        WORK EXPERIENCE

        Data Analyst
        ABC Corporation, 2021-Present
        - Analyze business data

        Intern
        XYZ Company, 2020-2021
        - Assisted with projects
        """
        experience = extract_experience(text, today=date(2026, 11, 13))

        # Should have two different jobs
        assert len(experience) == 2

        # Years come from each job's own date range, not the summary's "5 years"
        years_values = [exp.years for exp in experience]
        assert years_values == [5.0, 1.0]

    def test_experience_without_years_returns_none(self):
        """Test that jobs without clear duration info have years=None."""
        text = """
        WORK EXPERIENCE

        Software Engineer
        Tech Company
        - Developed applications
        """
        experience = extract_experience(text)

        assert len(experience) >= 1
        # Should have None for years, not a fabricated value
        assert experience[0].years is None


class TestExperienceCompanyAndDates:
    """Test company names and date-range durations in experience entries."""

    TODAY = date(2026, 11, 13)

    def test_company_from_line_after_title(self):
        """Test company is the text before the first comma on the next line."""
        text = """
        WORK EXPERIENCE
        Data Analyst
        ABC Corporation, Jackson, MS
        June 2021 - Present
        - Analyze business data
        """
        experience = extract_experience(text, today=self.TODAY)

        assert experience[0].company == "ABC Corporation"

    def test_month_precision_duration(self):
        """Test month-year ranges give month-precise durations."""
        text = """
        WORK EXPERIENCE
        Data Intern
        XYZ Tech Solutions, Jackson, MS
        May 2020 - May 2021
        """
        experience = extract_experience(text, today=self.TODAY)

        assert experience[0].years == 1.0

    def test_present_range_uses_reference_date(self):
        """Test ranges ending in Present are measured to the reference date."""
        text = """
        WORK EXPERIENCE
        Software Engineer
        Tech Solutions Inc
        July 2021 - Present
        """
        experience = extract_experience(text, today=self.TODAY)

        assert experience[0].years == 5.3

    def test_numeric_dates_and_pipe_separator(self):
        """Test "Company | MM/YYYY to MM/YYYY" lines."""
        text = """
        WORK EXPERIENCE
        Analyst
        Acme Co | 06/2019 to 03/2021
        """
        experience = extract_experience(text, today=self.TODAY)

        assert experience[0].company == "Acme Co"
        assert experience[0].years == 1.8

    def test_company_line_not_read_as_title(self):
        """Test the company line is consumed, not treated as another job."""
        text = """
        WORK EXPERIENCE
        Data Analyst
        Lead Generation Partners, 2019-2021
        """
        experience = extract_experience(text, today=self.TODAY)

        assert len(experience) == 1
        assert experience[0].company == "Lead Generation Partners"
        assert experience[0].years == 2.0

    def test_round_bullets_not_read_as_company(self):
        """Test that PDF bullet characters like U+25CF end the job header."""
        text = """
        WORK EXPERIENCE
        Machine Learning Intern
        Aug 2025 - Present
        \u25cf Built gradient-boosted regressors for water-quality targets
        \u25aa Wrote evaluation scripts
        """
        experience = extract_experience(text, today=self.TODAY)

        assert len(experience) == 1
        assert experience[0].company is None
        assert experience[0].years == 1.2

    def test_assistant_and_researcher_titles_detected(self):
        """Test titles such as Research Assistant are recognized."""
        text = """
        WORK EXPERIENCE
        Undergraduate Research Assistant
        Oct 2024 - Jul 2025
        - Ran experiments

        Graduate Researcher
        2022-2024
        """
        experience = extract_experience(text, today=self.TODAY)

        assert [e.title for e in experience] == [
            "Undergraduate Research Assistant",
            "Graduate Researcher",
        ]

    def test_title_keywords_match_whole_words(self):
        """Test that words containing a keyword (International, Engineering) are not titles."""
        text = """
        WORK EXPERIENCE
        Data Analyst
        International Example Paper Co
        2020-2022
        """
        experience = extract_experience(text, today=self.TODAY)

        assert len(experience) == 1
        assert experience[0].company == "International Example Paper Co"

    def test_company_above_title_layout(self):
        """Test the Company / Location / Title / Dates layout."""
        text = """
        EXPERIENCE
        Gulf Coast Example Labs
        Biloxi, MS
        Data Science Intern
        Jun 2025 - Aug 2025
        \u25cf Built forecasting models
        continued description of the work.
        Example Wireless Group | Example State University
        Starkville, MS
        Undergraduate Research Assistant
        Sep 2024 - May 2025
        \u25cf Ran signal experiments
        """
        experience = extract_experience(text, today=self.TODAY)

        assert [(e.title, e.company, e.years) for e in experience] == [
            ("Data Science Intern", "Gulf Coast Example Labs", 0.2),
            ("Undergraduate Research Assistant", "Example Wireless Group", 0.7),
        ]

    def test_company_above_ignores_previous_bullets(self):
        """Test a previous job's description is never used as the next company."""
        text = """
        WORK EXPERIENCE
        Data Analyst
        2021-2023
        - Built dashboards for the operations team.
        Junior Analyst
        2019-2021
        """
        experience = extract_experience(text, today=self.TODAY)

        assert [e.company for e in experience] == [None, None]

    def test_sample_fixture_companies_and_years(self):
        """Test the sample fixture yields companies and durations for both jobs."""
        text = (FIXTURES_DIR / "sample_resume.txt").read_text()
        experience = extract_experience(text, today=self.TODAY)

        assert [(e.title, e.company, e.years) for e in experience] == [
            ("Data Analyst", "ABC Corporation", 5.4),
            ("Data Intern", "XYZ Tech Solutions", 1.0),
        ]


class TestWorkExperienceExtraction:
    """Test that job titles are distinguished from descriptions."""

    def test_bullet_points_not_extracted_as_titles(self):
        """Test that bullet points/descriptions aren't extracted as job titles."""
        text = """
        WORK EXPERIENCE

        Data Analyst
        ABC Corporation, 2021-Present
        - Analyze business data using Python and SQL
        - Create visualizations and reports
        - Collaborate with stakeholders
        """
        experience = extract_experience(text)

        # Should only have "Data Analyst", not bullet point lines
        titles = [exp.title for exp in experience]
        assert "Data Analyst" in titles or any("Analyst" in t for t in titles)

        # Bullet points should NOT be extracted as titles
        assert not any(t.startswith("-") for t in titles)
        assert not any(t.lower().startswith("analyze") for t in titles)
        assert not any(t.lower().startswith("create") for t in titles)

    def test_short_descriptive_lines_avoided(self):
        """Test that project descriptions aren't extracted as job titles."""
        text = """
        WORK EXPERIENCE

        Senior Developer
        Tech Corp
        Led development of customer portal
        Implemented CI/CD pipeline
        """
        experience = extract_experience(text)

        # Should extract "Senior Developer", not description lines
        if experience:
            assert any("Developer" in exp.title for exp in experience)
            # Description lines should not be titles
            assert not any("portal" in exp.title.lower() for exp in experience)


class TestSectionHeadingDetection:
    """Test improved section detection."""

    def test_section_with_decorators(self):
        """Test section headers with === or --- decorators."""
        text = """
        === EDUCATION ===
        Bachelor of Science in Computer Science
        """
        section = find_section(text, "education")

        assert section is not None
        assert "Bachelor" in section

    def test_section_with_colon(self):
        """Test section headers with trailing colon."""
        text = """
        SKILLS:
        Python, SQL, JavaScript
        """
        section = find_section(text, "skills")

        assert section is not None
        assert "Python" in section

    def test_section_case_insensitive(self):
        """Test section detection is case insensitive."""
        text = """
        education
        Bachelor of Science
        """
        section = find_section(text, "education")

        assert section is not None

    def test_projects_section_ends_certifications(self):
        """Test that a PROJECTS heading ends the certifications section."""
        text = """
        CERTIFICATIONS
        - Tableau Desktop Specialist (2022)

        PROJECTS
        Customer Segmentation Analysis
        - Applied K-means clustering to segment customers
        """
        from jobconnect.resumes.parse_profile import extract_certifications

        assert extract_certifications(text) == ["Tableau Desktop Specialist (2022)"]

    def test_summary_heading_ends_section(self):
        """Test that a PROFESSIONAL SUMMARY heading ends the section before it."""
        text = """
        SKILLS
        Python, SQL

        PROFESSIONAL SUMMARY
        Analyst with strong communication skills
        """
        section = find_section(text, "skills")

        assert "Python" in section
        assert "communication" not in section

    def test_sample_resume_certifications_exclude_projects(self):
        """Test the sample fixture yields only its two certifications."""
        text = (FIXTURES_DIR / "sample_resume.txt").read_text()
        profile = parse_resume(text)

        assert profile.certifications == [
            "Google Data Analytics Professional Certificate (2021)",
            "Tableau Desktop Specialist (2022)",
        ]

    def test_certification_bullets_stripped(self):
        """Test that round and square bullets are removed from certifications."""
        from jobconnect.resumes.parse_profile import extract_certifications

        text = "CERTIFICATIONS\n\u25cf AWS Certified Cloud Practitioner\n\u25aa PMP Certification"

        assert extract_certifications(text) == [
            "AWS Certified Cloud Practitioner",
            "PMP Certification",
        ]


class TestUnknownDataHandling:
    """Test that unknown information is not fabricated."""

    def test_missing_education_not_fabricated(self):
        """Test that missing education results in empty list, not fake data."""
        text = """
        SUMMARY
        Experienced professional with strong skills.

        SKILLS
        Python, SQL
        """
        education = extract_education(text)

        # Should be empty, not have fabricated degrees
        assert len(education) == 0

    def test_missing_experience_not_fabricated(self):
        """Test that missing experience results in empty list."""
        text = """
        EDUCATION
        Bachelor of Science

        SKILLS
        Python
        """
        experience = extract_experience(text)

        assert len(experience) == 0

    def test_warnings_generated_for_missing_info(self):
        """Test that warnings are generated for missing information."""
        text = "John Doe\nContact: john@email.com"
        profile = parse_resume(text)

        # Should have warnings for missing sections
        assert len(profile.warnings) > 0
        warning_text = " ".join(profile.warnings).lower()
        assert any(word in warning_text for word in ("skills", "education", "experience"))


class TestIntegrationScenarios:
    """Integration tests with realistic resume scenarios."""

    def test_mixed_skill_formats(self):
        """Test resume with skills in multiple formats."""
        text = """
        SKILLS
        Programming: Python, JavaScript, C++, R
        Databases: SQL, MySQL, PostgreSQL
        Tools: Git, Docker
        """
        skills = extract_skills(text)

        assert "Python" in skills
        assert "JavaScript" in skills
        assert "C++" in skills
        assert "R" in skills
        assert "SQL" in skills
        assert "Git" in skills
        assert "Docker" in skills

    def test_multiple_degrees_different_levels(self):
        """Test resume with multiple degrees at different levels."""
        text = """
        EDUCATION

        Master of Science in Data Science
        University of Mississippi, 2022

        Bachelor of Science in Computer Science
        Mississippi State University, 2020
        """
        education = extract_education(text)

        assert len(education) == 2

        degrees = [e.degree for e in education]
        assert "Master of Science" in degrees or "Master of Arts" in degrees
        assert "Bachelor of Science" in degrees

    def test_complex_experience_section(self):
        """Test complex experience section with multiple jobs."""
        text = """
        WORK EXPERIENCE

        Senior Data Analyst
        ABC Corporation, 2021-Present
        - Lead data analysis projects
        - Mentor junior analysts

        Data Analyst
        XYZ Company, 2019-2021
        - Performed statistical analysis
        - Created dashboards

        Data Intern
        DEF Inc, Summer 2018
        - Assisted with data cleaning
        """
        experience = extract_experience(text)

        # Should extract multiple positions
        assert len(experience) >= 2

        # Check that we got actual job titles
        titles = [exp.title for exp in experience]
        assert any("Analyst" in t for t in titles)


class TestCompanyFirstFixture:
    """End-to-end parse of a fictional resume in Company / Location / Title layout."""

    def test_company_first_resume(self):
        """Test education, experience, and skills from the company-first fixture."""
        text = (FIXTURES_DIR / "sample_resume_company_first.txt").read_text()
        profile = parse_resume(text)
        experience = extract_experience(text, today=date(2026, 11, 13))

        assert [(e.degree, e.field) for e in profile.education] == [
            ("Bachelor of Science", "Computer Science")
        ]
        assert [(e.title, e.company, e.years) for e in experience] == [
            ("Data Science Intern", "Gulf Coast Example Labs", 0.2),
            ("Undergraduate Research Assistant", "Example Wireless Group", 0.7),
        ]
        assert {"Python", "PyTorch", "SQL", "Docker", "FastAPI"} <= set(profile.skills)
        assert profile.location == "Oxford, MS"
        assert profile.warnings == []


class TestFieldFollowedByLowercaseWord:
    """A field of study followed by "with" or "and" used to hide the whole degree."""

    @pytest.mark.parametrize("line, expected", [
        ("BS in Computer Science with Robotics Minor (GPA: 3.62)",
         ("Bachelor of Science", "Computer Science")),
        ("Bachelor of Arts in History and Political Science", ("Bachelor of Arts", "History")),
        ("B.S. Computer Science, 2020", ("Bachelor of Science", "Computer Science")),
    ])
    def test_degree_found(self, line, expected):
        education = extract_education("EDUCATION\n" + line)

        assert [(e.degree, e.field) for e in education] == [expected]


class TestBenchmarkLayouts:
    """Layouts found in the public resume benchmark (see docs/BEDROCK_INTEGRATION.md)."""

    @pytest.mark.parametrize("line, expected", [
        ("BS : Occupational Safety and Health , 2016 Columbia Southern University",
         ("Bachelor of Science", "Occupational Safety")),
        ("Bachelor's Degree : Business Administration , 1989 University of Central Oklahoma",
         ("Bachelor's Degree", "Business Administration")),
        ("Masters of Education : Agriculture Education", ("Master of Education",
                                                          "Agriculture Education")),
        ("MBA : Business Finance Strayer University - City , State", ("MBA", "Business Finance")),
        ("Associate of Science : Culinary Arts 2004 Example Institute",
         ("Associate of Science", "Culinary Arts")),
        ("Healthcare Management BBA Healthcare Management",
         ("Bachelor of Business Administration", "Healthcare Management")),
        ("ASSOCIATE OF SCIENCE DEGREE , X-Ray Science 2003", ("Associate of Science",
                                                              "X-Ray Science")),
        ("BS, Jackson State University", ("Bachelor of Science", None)),
        ("H.S 2004 Example High , City , State", ("High School Diploma", None)),
    ])
    def test_degree_layouts(self, line, expected):
        education = extract_education("Education and Training\n" + line)

        assert [(e.degree, e.field) for e in education][:1] == [expected]

    @pytest.mark.parametrize("line", [
        "Company Name City , State Warehouse Associate 01/2010 to 06/2011",
        "Sales Associate in Retail",
        "MS Excel and Word",
    ])
    def test_not_degrees(self, line):
        assert extract_education("Education\n" + line) == []

    def test_dates_above_title(self):
        text = ("Experience\n02/2016 to Current\nSenior Manager of Support Company Name\n"
                "- Led the team\n06/2013 to 01/2016\nSupport Manager Company Name\n")
        jobs = extract_experience(text, today=date(2026, 11, 15))

        assert [(j.title, j.years) for j in jobs] == [
            ("Senior Manager of Support Company Name", 10.8),
            ("Support Manager Company Name", 2.6),
        ]

    def test_title_line_with_dates(self):
        text = "Experience\nBale Inspector 01/2011 to 01/2012 Company Name City , State\n"
        jobs = extract_experience(text, today=date(2026, 11, 15))

        assert (jobs[0].title, jobs[0].years) == ("Bale Inspector", 1.0)

    def test_more_than_five_jobs(self):
        text = "Experience\n" + "".join(
            f"Cashier\nExample Store {n}, Jackson, MS\n{2000 + n} - {2001 + n}\n" for n in range(8))
        assert len(extract_experience(text)) == 8

    def test_certifications_outside_their_section(self):
        text = ("Summary\nCertified Food Safety Manager with 10 years in kitchens.\n"
                "Highlights\nPharmacist License, CPR and First Aid\n")
        assert extract_certifications(text) == [
            "Certified Food Safety Manager", "Pharmacist License", "CPR", "First Aid"]

    def test_certification_section_ends_at_highlights(self):
        text = "Certifications\nServSafe Manager\nHighlights\nTeam player\n"
        assert extract_certifications(text) == ["ServSafe Manager"]

    def test_non_tech_skills(self):
        skills = extract_skills("Skills\nGeneral ledger, payroll, recruiting, menu planning, "
                                "AutoCAD, legal research, Adobe Photoshop")
        assert {"General ledger", "Payroll", "Recruiting", "Menu planning", "AutoCAD",
                "Legal research", "Adobe Photoshop"} <= set(skills)


class TestDegreeNamesAndDateForms:
    """Gaps found in the AI reader's benchmark misses; both readers use these helpers."""

    @pytest.mark.parametrize("raw, name, level", [
        ("B.E", "Bachelor of Engineering", 2),
        ("M.Tech", "Master of Technology", 3),
        ("BBM", "Bachelor of Business Management", 2),
        ("A.S. Degree", "Associate of Science", 1),
        ("Masters Degree", "Master's Degree", 3),
        ("H.S", "High School Diploma", 0),
        ("B.Sc", "Bachelor of Science", 2),
        ("Bachelor of Science", "Bachelor of Science", 2),
    ])
    def test_degree_names(self, raw, name, level):
        from jobconnect.api.schemas import CandidateProfile, Education
        from jobconnect.matching.requirements import resume_degree_level
        from jobconnect.resumes.parse_profile import _normalize_degree

        assert _normalize_degree(raw) == name
        profile = CandidateProfile(education=[Education(degree=name)])
        assert resume_degree_level(profile) == level

    @pytest.mark.parametrize("text, years", [
        ("December'2008 - continuing", 17.9),
        ("Dec, 2008 to Present", 17.9),
        ("2010 till date", 16.0),
        ("01/2014 through 06/2016", 2.4),
        ("Sept 2015 - Jan 2018", 2.3),
    ])
    def test_date_forms(self, text, years):
        from jobconnect.resumes.parse_profile import _years_from_date_range

        assert _years_from_date_range(text, date(2026, 11, 15)) == years

    def test_word_before_year_is_not_a_month(self):
        from jobconnect.resumes.parse_profile import _years_from_date_range

        assert _years_from_date_range("Lead Generation Partners, 2019-2021",
                                      date(2026, 11, 15)) == 2.0
