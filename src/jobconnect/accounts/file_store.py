"""
Where original resume files are kept: a local folder in development, a private S3 bucket
with server-side encryption on AWS.

Keys are generated here (user id plus a random part), never taken from the uploaded file
name, so a file name cannot point outside the store.
"""

import os
import re
import secrets
from pathlib import Path
from typing import Optional, Protocol

from jobconnect.config import settings

_KEY_RE = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9_-]+\.(pdf|docx|txt)$")
_USER_ID_RE = re.compile(r"^[A-Za-z0-9-]+$")


def new_key(user_id: str, file_type: str) -> str:
    return f"{user_id}/{secrets.token_urlsafe(16)}.{file_type}"


def _user_prefix(user_id: str) -> str:
    if not _USER_ID_RE.match(user_id or ""):
        raise ValueError("Invalid user id")
    return f"{user_id}/"


def _check_key(key: str) -> str:
    if not _KEY_RE.match(key):
        raise ValueError("Invalid file key")
    return key


class FileStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def delete_user_files(self, user_id: str) -> None: ...


class LocalFileStore:
    """Files under one folder, readable only by the server's user."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / _check_key(key)

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def delete_user_files(self, user_id: str) -> None:
        """Every file kept for the user, including any an interrupted upload left behind."""
        folder = self.root / _user_prefix(user_id)
        if folder.is_dir():
            for path in folder.iterdir():
                path.unlink(missing_ok=True)
            folder.rmdir()


class S3FileStore:
    """Files in a private S3 bucket, encrypted at rest with the bucket's KMS key."""

    def __init__(self, bucket: str, client=None, prefix: str = "resumes/"):
        self.bucket = bucket
        self.prefix = prefix
        self._client = client

    def _get_client(self):
        if self._client is None:
            import boto3

            self._client = boto3.client("s3", region_name=settings.aws_region)
        return self._client

    def put(self, key: str, data: bytes) -> None:
        self._get_client().put_object(
            Bucket=self.bucket, Key=self.prefix + _check_key(key), Body=data,
            ServerSideEncryption="aws:kms",
        )

    def get(self, key: str) -> bytes:
        response = self._get_client().get_object(Bucket=self.bucket,
                                                 Key=self.prefix + _check_key(key))
        return response["Body"].read()

    def delete(self, key: str) -> None:
        self._get_client().delete_object(Bucket=self.bucket, Key=self.prefix + _check_key(key))

    def delete_user_files(self, user_id: str) -> None:
        """Every file kept for the user, including any an interrupted upload left behind."""
        client = self._get_client()
        prefix = self.prefix + _user_prefix(user_id)
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket,
                                                                     Prefix=prefix):
            keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if keys:
                result = client.delete_objects(Bucket=self.bucket,
                                               Delete={"Objects": keys, "Quiet": True})
                # S3 reports a key it could not delete in the reply instead of raising
                if result.get("Errors"):
                    raise OSError(f"S3 could not delete {len(result['Errors'])} file(s)")


def get_file_store(kind: Optional[str] = None) -> FileStore:
    kind = kind or settings.resume_storage
    if kind == "local":
        return LocalFileStore(Path(settings.resume_storage_dir))
    if kind == "s3":
        if not settings.resume_s3_bucket:
            raise ValueError("RESUME_S3_BUCKET is required when RESUME_STORAGE=s3")
        return S3FileStore(settings.resume_s3_bucket)
    raise ValueError(f"Unknown RESUME_STORAGE {kind!r}; expected 'local' or 's3'")
