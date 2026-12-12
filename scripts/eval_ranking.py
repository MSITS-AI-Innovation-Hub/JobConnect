#!/usr/bin/env python3
"""
Rank jobs for each labeled resume and score the top results against graded labels.

The labels file is JSON: {"resumes": {"<resume file name>": {"<job id>": grade, ...}}},
grades 0 (not a fit) to 3 (strong fit). Labels for real postings stay in data/mdes/
(gitignored); see docs/RANKING_EVAL.md.

Usage:
    python scripts/eval_ranking.py data/mdes/eval/labels.json
    python scripts/eval_ranking.py labels.json --show          # list each top 10 with grades
    python scripts/eval_ranking.py labels.json --embedder local --resumes data/fixtures
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.jobs.repository import JobRepository  # noqa: E402
from jobconnect.matching.duplicates import same_job_key  # noqa: E402
from jobconnect.matching.embeddings import get_embedder  # noqa: E402
from jobconnect.matching.evaluation import mean_score, score_ranking  # noqa: E402
from jobconnect.matching.rank import RANKER_VERSION, JobRecommender  # noqa: E402
from jobconnect.occupations.occupation_search import match_profile  # noqa: E402
from jobconnect.resumes import parse_profile  # noqa: E402
from jobconnect.resumes.extract_text import extract_text  # noqa: E402
from jobconnect.resumes.parse_profile import parse_resume  # noqa: E402

# Resumes with jobs ending "Present" count up to this date, so results do not drift with the
# calendar
AS_OF = date(2026, 11, 19)
# Resumes left out of the "without retail" mean: nearly all their graded jobs are strong fits,
# so any ranking scores about 1.0 and hides changes for the others
EASY = {"sample_resume_retail.txt"}


def _fixed_today(day: date):
    class FixedDate(date):
        @classmethod
        def today(cls):
            return day
    parse_profile.date = FixedDate


def by_job(repository, ranked_ids, graded):
    """
    Ranked ids and grades with postings of the same job (see duplicates.py) counted once:
    the ranker shows them as one result, so ten graded copies of one job are one good job.
    A job's grade is the best grade among its graded postings.
    """
    key = {}
    for job_id in set(ranked_ids) | set(graded):
        job = repository.get(job_id)
        key[job_id] = "|".join(same_job_key(job)) if job else job_id
    grades = {}
    for job_id, grade in graded.items():
        grades[key[job_id]] = max(grade, grades.get(key[job_id], 0))
    ranked = list(dict.fromkeys(key[j] for j in ranked_ids))
    return ranked, grades


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("labels", type=Path)
    parser.add_argument("--resumes", type=Path, default=Path("data/fixtures"),
                        help="folder holding the labeled resume files")
    parser.add_argument("--embedder", default=None, help="embedding provider (default: settings)")
    parser.add_argument("-k", type=int, default=10)
    parser.add_argument("--show", action="store_true", help="list each top k with grades")
    parser.add_argument("--as-of", type=date.fromisoformat, default=AS_OF,
                        help=f"date that 'Present' means in resumes (default {AS_OF})")
    args = parser.parse_args()
    _fixed_today(args.as_of)

    labels = json.loads(args.labels.read_text())["resumes"]
    recommender = JobRecommender(JobRepository.from_url(None), get_embedder(args.embedder),
                                 refresh_missing=False)
    print(f"ranker {RANKER_VERSION}, embedder {recommender.embedder.name}, top {args.k}")
    print(f"{'resume':<40} {'ndcg':>6} {'prec':>6} {'weak':>5} {'unjudged':>9} "
          f"{'graded-only ndcg':>17}")
    scores, graded_scores, names = [], [], []
    for name, graded in labels.items():
        profile = parse_resume(extract_text(str(args.resumes / name))["extracted_text"])
        # More than k, so the graded-only score (unjudged jobs skipped) also has k jobs
        result = recommender.recommend(profile, top_k=args.k * 5,
                                       occupations=match_profile(profile))
        ids, graded_jobs = by_job(recommender.repository, [m.job.id for m in result.matches],
                                  graded)
        score = score_ranking(ids, graded_jobs, args.k)
        graded_only = score_ranking([i for i in ids if i in graded_jobs], graded_jobs, args.k)
        scores.append(score)
        graded_scores.append(graded_only)
        names.append(name)
        print(f"{name:<40} {score.ndcg:>6.3f} {score.precision:>6.2f} {score.weak:>5} "
              f"{score.unjudged:>9} {graded_only.ndcg:>17.3f}")
        if args.show:
            for i, m in enumerate(result.matches[:args.k], 1):
                grade = graded.get(m.job.id, "?")
                print(f"    {i:2d} [{grade}] {m.score:.3f} {m.job.title[:70]}")
    for label, keep in (("mean", lambda n: True), ("mean without retail", lambda n: n not in EASY)):
        total = mean_score([s for s, n in zip(scores, names) if keep(n)])
        graded_total = mean_score([s for s, n in zip(graded_scores, names) if keep(n)])
        print(f"{label:<40} {total.ndcg:>6.3f} {total.precision:>6.2f} {total.weak:>5} "
              f"{total.unjudged:>9} {graded_total.ndcg:>17.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
