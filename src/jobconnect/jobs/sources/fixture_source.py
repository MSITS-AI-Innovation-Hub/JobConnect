"""
Job source backed by the synthetic fixture file (data/fixtures/sample_jobs.json).
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from jobconnect.config import settings
from jobconnect.jobs.sources.base import JobPage, JobSource, SourceFetchError


class FixtureJobSource(JobSource):
    """Reads every synthetic job from a JSON file; each read is a full snapshot."""

    name = "fixture"
    full_snapshot = True

    def __init__(self, path: Optional[Path] = None, page_size: int = 20):
        self.path = Path(path) if path else settings.fixtures_dir / "sample_jobs.json"
        self.page_size = page_size
        self._records: Optional[List[Dict[str, Any]]] = None

    def _load(self) -> List[Dict[str, Any]]:
        if self._records is None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                raise SourceFetchError(f"Cannot read fixture file {self.path}: {e}") from e
            if not isinstance(data, list):
                raise SourceFetchError(f"Fixture file {self.path} must contain a JSON list.")
            self._records = data
        return self._records

    def fetch_page(
        self, cursor: Optional[str] = None, updated_since: Optional[datetime] = None
    ) -> JobPage:
        records = self._load()
        start = int(cursor or 0)
        end = start + self.page_size
        return JobPage(
            records=records[start:end],
            next_cursor=str(end) if end < len(records) else None,
        )
