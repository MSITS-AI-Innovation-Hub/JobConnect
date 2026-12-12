"""
Normalize raw job records from any source into a JobRecord.

Cleans HTML and whitespace, converts dates to UTC, keeps only http(s) links, and maps
employment and remote types to a small fixed vocabulary. A missing or malformed optional
field becomes None; only a missing job ID or title rejects the record.
"""

import hashlib
import json
import re
from datetime import date, datetime, timezone
from html import unescape
from html.parser import HTMLParser
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from pydantic import BaseModel

SOC_CODE_RE = re.compile(r"^\d{2}-\d{4}(\.\d{2})?$")
SOURCE_NAME_RE = re.compile(r"^[a-z0-9_]+$")

EMPLOYMENT_TYPES = {
    "full-time": "full-time", "fulltime": "full-time", "full": "full-time",
    "part-time": "part-time", "parttime": "part-time", "part": "part-time",
    "full-or-part-time": "full-or-part-time",
    "contract": "contract", "contractor": "contract",
    "temporary": "temporary", "temp": "temporary", "seasonal": "temporary",
    "internship": "internship", "intern": "internship",
}
REMOTE_TYPES = {
    "on-site": "on-site", "onsite": "on-site", "in-person": "on-site", "office": "on-site",
    "hybrid": "hybrid",
    "remote": "remote", "fully-remote": "remote", "work-from-home": "remote",
}

# Fields that describe the posting; a change in any of them means the job was updated
CONTENT_FIELDS = (
    "title", "company", "location", "description", "requirements", "soc_code",
    "employment_type", "remote_type", "apply_url", "posted_at", "updated_at", "expires_at",
    "source_status",
)

_BLOCK_TAGS = {"p", "br", "div", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}


class InvalidJobRecordError(ValueError):
    """Raised when a raw record cannot be used at all (no job ID or no title)."""


class JobRecord(BaseModel):
    """A cleaned job posting, ready to store."""

    source: str
    source_job_id: str
    title: str
    company: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    requirements: Optional[str] = None
    soc_code: Optional[str] = None
    employment_type: Optional[str] = None
    remote_type: Optional[str] = None
    apply_url: Optional[str] = None
    posted_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    source_status: Optional[str] = None
    is_synthetic: bool = False

    def content_hash(self) -> str:
        """Stable hash of the posting content (no sync timestamps)."""
        data = {f: getattr(self, f) for f in CONTENT_FIELDS}
        payload = json.dumps(data, sort_keys=True, default=_json_default)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _json_default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Unsupported type {type(value)!r}")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_text(value: Any, multiline: bool = True) -> Optional[str]:
    """Strip HTML tags and entities, collapse whitespace, and return None if empty."""
    if value is None:
        return None
    text = str(value)
    if "<" in text and ">" in text:
        parser = _TextExtractor()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    text = unescape(text).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return None
    return "\n".join(lines) if multiline else " ".join(lines)


def parse_datetime(value: Any) -> Optional[datetime]:
    """Parse an ISO date or datetime into an aware UTC datetime; None if unusable."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day)
    else:
        text = str(value).strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def clean_url(value: Any) -> Optional[str]:
    """Keep only absolute http(s) URLs."""
    text = clean_text(value, multiline=False)
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    return text


def _vocab(value: Any, mapping: Dict[str, str]) -> Optional[str]:
    text = clean_text(value, multiline=False)
    if not text:
        return None
    key = re.sub(r"[\s_]+", "-", text.lower())
    return mapping.get(key) or mapping.get(key.replace("-", ""))


def _remote_type(value: Any) -> Optional[str]:
    """A remote type from the vocabulary, or from a phrase like "Remote - US" or "Telework"."""
    exact = _vocab(value, REMOTE_TYPES)
    if exact:
        return exact
    text = (clean_text(value, multiline=False) or "").lower()
    if "hybrid" in text:
        return "hybrid"
    if re.search(r"\b(?:remote|telework|telecommute|work from home|wfh)\b", text):
        return "remote"
    if re.search(r"\b(?:on-?site|in[- ]person)\b", text):
        return "on-site"
    return None


def _flag(value: Any) -> bool:
    """A yes/no field, reading the strings "false", "no", and "0" as False."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "y")
    return bool(value)


def clean_soc_code(value: Any) -> Optional[str]:
    """Keep a SOC/O*NET-SOC code only if it is well formed. Never converted or guessed."""
    text = clean_text(value, multiline=False)
    return text if text and SOC_CODE_RE.match(text) else None


def normalize_record(raw: Dict[str, Any], source: str) -> JobRecord:
    """Turn one raw source record into a JobRecord, or raise InvalidJobRecordError."""
    if not SOURCE_NAME_RE.match(source):
        raise ValueError(f"Invalid source name {source!r}")
    if not isinstance(raw, dict):
        raise InvalidJobRecordError("Record is not an object.")

    source_job_id = clean_text(raw.get("source_job_id"), multiline=False)
    if not source_job_id:
        raise InvalidJobRecordError("Record has no source_job_id.")
    title = clean_text(raw.get("title"), multiline=False)
    if not title:
        raise InvalidJobRecordError(f"Record {source_job_id} has no title.")

    status = clean_text(raw.get("status"), multiline=False)
    return JobRecord(
        source=source,
        source_job_id=source_job_id,
        title=title,
        company=clean_text(raw.get("company"), multiline=False),
        location=clean_text(raw.get("location"), multiline=False),
        description=clean_text(raw.get("description")),
        requirements=clean_text(raw.get("requirements")),
        soc_code=clean_soc_code(raw.get("soc_code")),
        employment_type=_vocab(raw.get("employment_type"), EMPLOYMENT_TYPES),
        remote_type=_remote_type(raw.get("remote_type")),
        apply_url=clean_url(raw.get("apply_url")),
        posted_at=parse_datetime(raw.get("posted_at")),
        updated_at=parse_datetime(raw.get("updated_at")),
        expires_at=parse_datetime(raw.get("expires_at")),
        source_status=status.lower() if status else None,
        is_synthetic=_flag(raw.get("is_synthetic", False)),
    )
