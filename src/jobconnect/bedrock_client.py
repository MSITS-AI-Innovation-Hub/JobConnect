"""
The one place that creates Amazon Bedrock clients (embeddings and the LLM resume parser).

boto3 is an optional dependency (pip install -e ".[aws]") and is imported only when a client
is first needed, so local development and tests work without it.

Credentials, in order: a Bedrock API key (AWS_BEARER_TOKEN_BEDROCK, in the environment or
.env), access keys set in .env, then the standard AWS chain (an IAM role on AWS, or
~/.aws/credentials or an SSO profile locally).
"""

import os
from typing import Optional

from jobconnect.config import settings

BEARER_ENV = "AWS_BEARER_TOKEN_BEDROCK"

# Error codes that mean the account or model access is not set up, not a passing failure.
SETUP_ERROR_CODES = {
    "AccessDeniedException",
    "UnrecognizedClientException",
    "ResourceNotFoundException",
    "ExpiredTokenException",
}


class BedrockUnavailableError(RuntimeError):
    """boto3 is missing or no region is set, so no client can be created."""


def error_code(exc: Exception) -> str:
    """The AWS error code of a botocore ClientError, or the exception's class name."""
    # Timeouts and dropped connections carry response=None, not a dict
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    code = error.get("Code", "") if isinstance(error, dict) else ""
    return code or type(exc).__name__


def is_setup_error(exc: Exception) -> bool:
    """True when the error means credentials, permissions, or model access are missing."""
    return error_code(exc) in SETUP_ERROR_CODES or type(exc).__name__ in (
        "NoCredentialsError",
        "PartialCredentialsError",
    )


def runtime_client(region: Optional[str], read_timeout: float, max_attempts: int = 3):
    """
    A bedrock-runtime client.

    Short connect and read timeouts cap a stalled request instead of waiting minutes
    (botocore's default connect timeout alone is 60 seconds).
    """
    try:
        import boto3
        from botocore.config import Config
    except ImportError as e:
        raise BedrockUnavailableError("boto3 is not installed") from e
    if not region:
        raise BedrockUnavailableError("no region is set")
    # botocore reads a Bedrock API key only from the process environment, so a key from .env
    # is copied there. An existing environment value wins.
    if settings.aws_bearer_token_bedrock:
        os.environ.setdefault(BEARER_ENV, settings.aws_bearer_token_bedrock)
    kwargs = {
        "region_name": region,
        "config": Config(retries={"max_attempts": max_attempts, "mode": "adaptive"},
                         connect_timeout=3, read_timeout=read_timeout),
    }
    # Explicit keys only when both are set (with the session token that temporary SSO or
    # assumed-role keys need); otherwise boto3's default chain finds them.
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        kwargs.update(
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            aws_session_token=settings.aws_session_token,
        )
    return boto3.client("bedrock-runtime", **kwargs)
