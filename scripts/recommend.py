#!/usr/bin/env python3
"""
Recommend stored jobs for a resume, with the evidence behind each one.

Needs jobs in the database (python scripts/sync_jobs.py) and the embedding model
(python scripts/download_model.py). Occupation matching is used when the O*NET catalog
has been downloaded (python scripts/load_onet.py).

Usage:
    python scripts/recommend.py data/fixtures/sample_resume_nurse.txt
    python scripts/recommend.py resume.pdf --location Jackson --top 5
    python scripts/recommend.py resume.pdf --embedder bedrock
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402
from jobconnect.jobs.repository import JobRepository  # noqa: E402
from jobconnect.matching.embeddings import (  # noqa: E402
    PROVIDERS,
    EmbeddingModelNotFoundError,
    get_embedder,
)
from jobconnect.matching.rank import JobRecommender  # noqa: E402
from jobconnect.occupations.occupation_search import match_profile  # noqa: E402
from jobconnect.occupations.onet_loader import CatalogNotFoundError  # noqa: E402
from jobconnect.resumes.extract_text import extract_text  # noqa: E402
from jobconnect.resumes.parse_profile import parse_resume  # noqa: E402


def _pct(value):
    return "  -  " if value is None else f"{value:.2f}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Recommend jobs for a resume")
    parser.add_argument("resume", type=Path, help="PDF, DOCX, or TXT resume")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--location", help="city text, e.g. Jackson (remote jobs included)")
    parser.add_argument("--remote-only", action="store_true")
    parser.add_argument("--embedder", choices=PROVIDERS,
                        help=f"embedding provider (default: {settings.embedding_provider})")
    parser.add_argument("--simple-embeddings", action="store_true",
                        help="same as --embedder hashing (word overlap, no model)")
    parser.add_argument("--database-url")
    args = parser.parse_args()

    repository = JobRepository.from_url(args.database_url)
    if repository.count() == 0:
        print("No jobs stored yet. Run: python scripts/sync_jobs.py")
        return 1

    profile = parse_resume(extract_text(args.resume)["extracted_text"])
    try:
        occupations = match_profile(profile)
    except CatalogNotFoundError:
        occupations = None

    embedder = get_embedder("hashing" if args.simple_embeddings else args.embedder)
    try:
        result = JobRecommender(repository, embedder).recommend(
            profile, top_k=args.top, location=args.location, remote_only=args.remote_only,
            occupations=occupations,
        )
    except EmbeddingModelNotFoundError as e:
        print(e)
        return 1

    print(f"Searched {result.total_jobs_searched} active jobs "
          f"({result.embedding_model}, {result.processing_time_ms:.0f} ms)\n")
    for rank, match in enumerate(result.matches, 1):
        job = match.job
        print(f"{rank}. {job.title} | {job.company} | {job.location}"
              f"   match score {match.score:.2f}")
        print(f"   meaning {_pct(match.semantic_similarity)}   skills {_pct(match.skill_match)}"
              f"   requirements {_pct(match.requirements_match)}")
        print(f"   {match.explanation}")
        if match.missing_requirements:
            print(f"   Missing: {'; '.join(match.missing_requirements)}")
        print()
    for warning in result.warnings:
        print(f"Note: {warning}")
    print(result.notice)
    return 0


if __name__ == "__main__":
    sys.exit(main())
