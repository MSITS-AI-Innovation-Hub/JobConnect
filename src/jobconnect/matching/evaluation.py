"""
Measure a ranking against graded labels.

Labels grade how well a job fits a resume: 0 not a fit, 1 weak, 2 reasonable, 3 strong.
A job in the ranking without a label counts as 0 and is reported as unjudged, so a ranker
change that brings in new jobs shows how many still need a grade.

- ndcg: normalized discounted cumulative gain at k (1.0 means the best possible order of
  the graded jobs)
- precision: share of the top k graded 2 or 3
- weak: number of the top k graded 0 or 1
"""

import math
from dataclasses import dataclass
from typing import Dict, List, Sequence

GOOD_GRADE = 2


@dataclass(frozen=True)
class RankingScore:
    ndcg: float
    precision: float
    weak: int
    unjudged: int


def _dcg(grades: Sequence[int]) -> float:
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades))


def score_ranking(ranked_ids: Sequence[str], labels: Dict[str, int], k: int = 10) -> RankingScore:
    """Score the first k ranked job ids against one resume's labels."""
    top = list(ranked_ids)[:k]
    grades = [labels.get(job_id, 0) for job_id in top]
    ideal = _dcg(sorted(labels.values(), reverse=True)[:k])
    return RankingScore(
        ndcg=round(_dcg(grades) / ideal, 3) if ideal else 0.0,
        precision=round(sum(g >= GOOD_GRADE for g in grades) / k, 3) if k else 0.0,
        weak=sum(job_id in labels and labels[job_id] < GOOD_GRADE for job_id in top),
        unjudged=sum(job_id not in labels for job_id in top),
    )


def mean_score(scores: List[RankingScore]) -> RankingScore:
    """Average over resumes (weak and unjudged are totals)."""
    if not scores:
        return RankingScore(0.0, 0.0, 0, 0)
    return RankingScore(
        ndcg=round(sum(s.ndcg for s in scores) / len(scores), 3),
        precision=round(sum(s.precision for s in scores) / len(scores), 3),
        weak=sum(s.weak for s in scores),
        unjudged=sum(s.unjudged for s in scores),
    )
