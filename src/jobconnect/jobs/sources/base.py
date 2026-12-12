"""
Common interface for job data sources.

Every source (synthetic fixtures today; an approved MDES API, export, or NLx feed later)
returns raw records page by page. Ingestion normalizes and stores them, so ranking code
never depends on where jobs came from.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional


class SourceNotConfiguredError(RuntimeError):
    """The source cannot run yet; ``missing`` lists what is needed."""

    def __init__(self, source: str, missing: List[str]):
        self.source = source
        self.missing = missing
        super().__init__(f"Job source '{source}' is not configured. Missing: {'; '.join(missing)}")


class SourceFetchError(RuntimeError):
    """A page could not be fetched; ingestion stops and changes nothing."""


@dataclass
class JobPage:
    """One page of raw records and the cursor for the next page (None when done)."""

    records: List[Dict[str, Any]] = field(default_factory=list)
    next_cursor: Optional[str] = None


class JobSource(ABC):
    """A provider of job postings."""

    #: Short lowercase name stored with every job (e.g. "fixture")
    name: str = ""

    #: True if one complete fetch returns every open posting. Only then may jobs missing
    #: from the fetch be marked inactive.
    full_snapshot: bool = False

    @abstractmethod
    def fetch_page(
        self, cursor: Optional[str] = None, updated_since: Optional[datetime] = None
    ) -> JobPage:
        """Return one page of raw records."""

    def iter_pages(self, updated_since: Optional[datetime] = None) -> Iterator[JobPage]:
        cursor: Optional[str] = None
        while True:
            page = self.fetch_page(cursor=cursor, updated_since=updated_since)
            yield page
            if not page.next_cursor:
                return
            cursor = page.next_cursor
