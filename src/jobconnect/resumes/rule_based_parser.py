"""
Rule-based resume parser using keyword matching and pattern extraction.

This is the baseline parser that uses deterministic rules to extract
candidate information from resumes.
"""

from typing import List, Optional

from jobconnect.api.schemas import CandidateProfile
from jobconnect.resumes.parse_profile import (
    extract_certifications,
    extract_education,
    extract_experience,
    extract_location,
    extract_skills,
)
from jobconnect.resumes.parser_interface import ResumeParser


class RuleBasedParser(ResumeParser):
    """
    Rule-based resume parser using keyword matching and regex patterns.

    This parser uses:
    - Predefined skill keywords
    - Regex patterns for degrees and job titles
    - Section detection for structure
    - No external API calls
    """

    def __init__(self):
        """Initialize rule-based parser."""
        pass

    @property
    def parser_type(self) -> str:
        """Return parser type identifier."""
        return "rule_based"

    def parse(self, text: str, page_images: Optional[List[bytes]] = None) -> CandidateProfile:
        """
        Parse resume text using rule-based extraction.

        Args:
            text: Resume text extracted from PDF/DOCX/TXT
            page_images: Ignored (this parser reads text only)

        Returns:
            CandidateProfile with extracted fields
        """
        warnings = []

        if len(text) < 100:
            warnings.append("Resume text is very short, extraction may be incomplete")

        # Extract basic information
        location = extract_location(text)

        # Extract structured sections
        skills = extract_skills(text)
        education = extract_education(text)
        experience = extract_experience(text)
        certifications = extract_certifications(text)

        # Add warnings for missing information
        if not skills:
            warnings.append("No skills detected - resume may need manual review")
        if not education:
            warnings.append("No education information found")
        if not experience:
            warnings.append("No work experience detected")

        return CandidateProfile(
            skills=skills,
            education=education,
            experience=experience,
            certifications=certifications,
            location=location,
            warnings=warnings,
        )
