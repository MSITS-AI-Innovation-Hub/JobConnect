#!/usr/bin/env python3
"""
Simple script to test the resume parser with any resume file.

Usage:
    python scripts/test_parser.py <path_to_resume>

Example:
    python scripts/test_parser.py data/fixtures/sample_resume.txt
"""

import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.resumes.extract_text import extract_text
from jobconnect.resumes.parse_profile import parse_resume


def test_resume(resume_path: str):
    """Parse and display resume information."""

    resume_file = Path(resume_path)

    if not resume_file.exists():
        print(f"Error: File not found: {resume_path}")
        return

    print(f"Parsing: {resume_file.name}")
    print("=" * 70)

    try:
        # Extract text
        result = extract_text(resume_file)
        text = result["extracted_text"]

        # Each format reports its own size metric
        for key, label in (("page_count", "pages"), ("paragraph_count", "paragraphs"),
                           ("line_count", "lines")):
            if key in result:
                print(f"\nExtracted {result[key]} {label}, {len(text)} characters")
                break

        if result.get("warnings"):
            print(f"Warnings: {', '.join(result['warnings'])}")

        if result.get("needs_ocr") and not text:
            print("\nNo text to parse: this file needs OCR.")
            return

        # Parse resume
        profile = parse_resume(text)

        # Display results
        print("\n--- PARSED PROFILE ---\n")

        if profile.location:
            print(f"Location: {profile.location}")

        print(f"\nSkills ({len(profile.skills)}):")
        if profile.skills:
            for skill in sorted(profile.skills):
                print(f"  - {skill}")
        else:
            print("  (none found)")

        print(f"\nEducation ({len(profile.education)}):")
        if profile.education:
            for edu in profile.education:
                parts = []
                if edu.degree:
                    parts.append(edu.degree)
                if edu.field:
                    parts.append(f"in {edu.field}")
                if edu.institution:
                    parts.append(f"at {edu.institution}")
                if edu.year:
                    parts.append(f"({edu.year})")
                print(f"  - {' '.join(parts)}")
        else:
            print("  (none found)")

        print(f"\nExperience ({len(profile.experience)}):")
        if profile.experience:
            for exp in profile.experience:
                parts = [exp.title] if exp.title else ["Unknown position"]
                if exp.company:
                    parts.append(f"at {exp.company}")
                if exp.years:
                    parts.append(f"({exp.years} years)")
                print(f"  - {' '.join(parts)}")
        else:
            print("  (none found)")

        if profile.certifications:
            print(f"\nCertifications ({len(profile.certifications)}):")
            for cert in profile.certifications:
                print(f"  - {cert}")

        if profile.warnings:
            print("\nParser Warnings:")
            for warning in profile.warnings:
                print(f"  - {warning}")

        print("\n" + "=" * 70)
        print("Parsing completed successfully!")

    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        print("\nTesting with sample resume...")
        test_resume("data/fixtures/sample_resume.txt")
    else:
        test_resume(sys.argv[1])
