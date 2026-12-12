"""
How close a posting's title is to the job titles in the resume.

Both titles are cut into words the way the O*NET occupation matcher does (lowercase,
singular, without words like "senior" or "intern"), and the shared words are weighted by how
rare they are among O*NET job titles: "nurse" says more than "assistant". The result is the
best match over the resume's titles, 0 (no shared word) to 1 (the same words).

Older roles count less: resumes list the latest job first, and someone who moved from patient
care technician to registered nurse is looking for nurse jobs. The second title counts 0.85,
the third 0.7, and so on.

This gives the occupation signal without relying on the job feed's occupation codes, which
are missing or coarse for many postings.
"""

import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from jobconnect.occupations.occupation_search import title_tokens

logger = logging.getLogger("jobconnect.matching")

# Factor for the 1st, 2nd, 3rd, ... title in the resume (the last value for any later one)
RECENCY = (1.0, 0.85, 0.7, 0.6, 0.5)


@dataclass(frozen=True)
class TitleMatch:
    score: float  # 0 to 1
    resume_title: Optional[str]  # the resume title that matched best


@lru_cache(maxsize=1)
def _word_weights() -> Tuple[Dict[str, float], float]:
    """Rarity weights of title words in the O*NET catalog, or equal weights without it."""
    try:
        from jobconnect.occupations.occupation_search import get_matcher

        matcher = get_matcher()
        return matcher._title_idf, matcher._unknown_idf
    except Exception as e:  # catalog not downloaded
        logger.warning("title_weights_unavailable error=%s", type(e).__name__)
        return {}, 1.0


@lru_cache(maxsize=50_000)
def _tokens(title: str) -> FrozenSet[str]:
    return title_tokens(title)


class TitleMatcher:
    """Compares posting titles with one resume's job titles."""

    def __init__(self, resume_titles: Sequence[str]):
        self.weights, self.unknown = _word_weights()
        self.resume = [(t, _tokens(t), self._weight(_tokens(t))) for t in resume_titles if t]
        self.resume = [r for r in self.resume if r[1]]

    def _weight(self, tokens: FrozenSet[str]) -> float:
        return sum(self.weights.get(t, self.unknown) for t in tokens)

    def __bool__(self) -> bool:
        return bool(self.resume)

    def match(self, job_title: str) -> Optional[TitleMatch]:
        """The best match over the resume's titles, or None if the resume has no titles."""
        if not self.resume:
            return None
        job = _tokens(job_title or "")
        if not job:
            return TitleMatch(0.0, None)
        job_weight = self._weight(job)
        best: List = [0.0, None]
        for position, (title, tokens, weight) in enumerate(self.resume):
            shared = tokens & job
            if not shared:
                continue
            score = (self._weight(shared) / math.sqrt(weight * job_weight)
                     * RECENCY[min(position, len(RECENCY) - 1)])
            if score > best[0]:
                best = [score, title]
        return TitleMatch(round(min(1.0, best[0]), 3), best[1])
