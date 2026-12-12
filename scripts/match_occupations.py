#!/usr/bin/env python3
"""
Parse a resume and show the O*NET occupations it matches.

Usage:
    python scripts/match_occupations.py data/fixtures/sample_resume.txt
    python scripts/match_occupations.py resume.pdf --top 8
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.occupations.occupation_search import match_profile  # noqa: E402
from jobconnect.occupations.onet_loader import CatalogNotFoundError  # noqa: E402
from jobconnect.resumes.extract_text import extract_text  # noqa: E402
from jobconnect.resumes.parse_profile import parse_resume  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Match a resume to O*NET occupations")
    parser.add_argument("resume", type=Path, help="PDF, DOCX, or TXT resume")
    parser.add_argument("--top", type=int, default=5, help="number of occupations to show")
    args = parser.parse_args()

    text = extract_text(args.resume)["extracted_text"]
    profile = parse_resume(text)
    try:
        result = match_profile(profile, top_k=args.top)
    except CatalogNotFoundError as e:
        print(e)
        return 1

    print(f"Titles: {', '.join(e.title for e in profile.experience if e.title) or '(none)'}")
    print(f"Skills: {', '.join(profile.skills) or '(none)'}")
    print(f"O*NET catalog: {result.catalog_version}\n")

    for rank, c in enumerate(result.candidates, 1):
        print(f"{rank}. {c.title} ({c.onet_code})  score {c.score:.2f}, {c.confidence}")
        for e in c.matched_titles:
            print(f"     title: {e.resume_title!r} ~ {e.onet_title!r} ({e.similarity:.2f})")
        if c.matched_skills:
            print(f"     skills: {', '.join(c.matched_skills)}")
        print(f"     .00 code: {c.mapping.target_code or '-'}  ({c.mapping.reason})")

    if result.targets:
        print("\nValidated .00 codes (MDES support not yet known):")
        for t in result.targets:
            print(f"  {t.target_code} {t.target_title}  from {', '.join(t.source_codes)}")
    for warning in result.warnings:
        print(f"\nNote: {warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
