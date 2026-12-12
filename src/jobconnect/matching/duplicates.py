"""
Spot postings that are the same job at another place.

Large employers post one opening per store or route (for example "SALES ASSOCIATE in
EXAMPLETOWN MS S00001" and "SALES ASSOCIATE in OTHERTOWN MS S00002"), which can fill a whole
page of results. Two postings are the same job when they have the same employer and the same
title once store numbers, requisition codes, and town names are taken out. A short number on
its own stays ("Analyst 3" is a different level from "Analyst 4"). Postings without a named
employer ("Confidential Employer") are never grouped.
"""

import re
from typing import Tuple

from jobconnect.api.schemas import JobPosting

_WORD_RE = re.compile(r"[a-z0-9]+")
# "in EXAMPLETOWN MS": the store's town, which is not always the posting's listed place
_IN_TOWN_RE = re.compile(r"\bin\s+[a-z .'-]{2,40}?\s+(?:ms|mississippi)\b")
_DROP = {"in", "at", "ms", "mississippi"}
_NO_EMPLOYER_RE = re.compile(r"confidential|not (?:listed|disclosed)|unknown|^employer$",
                             re.IGNORECASE)


def _words(text: str) -> list:
    return _WORD_RE.findall((text or "").lower())


def _code(word: str) -> bool:
    """A store number or requisition code, not a short level number like "3"."""
    return any(c.isdigit() for c in word) and not (word.isdigit() and len(word) <= 2)


def same_job_key(job: JobPosting) -> Tuple[str, str]:
    """(employer, title) with codes and places left out; unique for an unnamed employer."""
    company = (job.company or "").strip()
    if not company or _NO_EMPLOYER_RE.search(company):
        return "", f"id:{job.id}"
    place = set(_words(job.location or ""))
    title = [w for w in _words(_IN_TOWN_RE.sub(" ", (job.title or "").lower()))
             if not _code(w) and w not in _DROP and w not in place]
    return " ".join(_words(company)), " ".join(title) or (job.title or "").lower()
