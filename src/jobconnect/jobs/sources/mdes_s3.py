"""
An S3 copy of the collected MDES postings file (see mdes_wings.CollectionStore).

On AWS each task starts with an empty disk, so the daily refresh downloads the file from S3,
adds the new postings, and uploads it back. The bucket's default encryption applies; the
file holds public job postings only.
"""

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Tuple

from jobconnect.config import settings

CONTENT_TYPE = "application/x-ndjson"
# Bucket naming rules (lowercase letters, digits, dots, hyphens; 3-63 characters)
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_MISSING_CODES = {"NoSuchKey", "404", "NotFound"}


def parse_s3_uri(uri: str) -> Tuple[str, str]:
    """(bucket, key) from "s3://bucket/key". Raises ValueError for anything else."""
    if not isinstance(uri, str) or not uri.startswith("s3://"):
        raise ValueError("Expected an S3 URI like s3://bucket/path/file.jsonl")
    bucket, _, key = uri[len("s3://"):].partition("/")
    if not _BUCKET_RE.match(bucket):
        raise ValueError(f"Invalid S3 bucket name {bucket!r}")
    if not key or key.startswith("/") or key.endswith("/") or "//" in key:
        raise ValueError("The S3 URI must name a file, e.g. s3://bucket/path/file.jsonl")
    return bucket, key


def make_client():
    import boto3

    return boto3.client("s3", region_name=settings.aws_region)


def _is_missing(error: Exception) -> bool:
    response = getattr(error, "response", None) or {}
    return str((response.get("Error") or {}).get("Code")) in _MISSING_CODES


def download_store(uri: str, path: Path, client=None) -> bool:
    """
    Copy the S3 object to ``path`` (replacing it). Returns False, and leaves ``path`` as it
    was, if the object does not exist; any other error is raised.

    Without s3:ListBucket on the bucket, S3 answers a missing key with AccessDenied, which is
    raised like any other error.
    """
    bucket, key = parse_s3_uri(uri)
    client = client or make_client()
    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except Exception as e:
        if _is_missing(e):
            return False
        raise
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write next to the target, then replace it, so a broken download leaves no half file
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as handle:
            shutil.copyfileobj(response["Body"], handle)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return True


def upload_store(path: Path, uri: str, client=None) -> None:
    """Put the local file at the S3 URI, replacing the object there."""
    bucket, key = parse_s3_uri(uri)
    client = client or make_client()
    client.put_object(Bucket=bucket, Key=key, Body=Path(path).read_bytes(),
                      ContentType=CONTENT_TYPE)
