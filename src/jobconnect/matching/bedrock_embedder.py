"""
Embeddings from Amazon Bedrock: Amazon Nova Multimodal Embeddings (default) or Amazon Titan
Text Embeddings V2, chosen by BEDROCK_EMBEDDING_MODEL_ID.

The client and credentials come from jobconnect.bedrock_client. The account also needs model
access to the embedding model enabled in the Bedrock console for the chosen region.

The resume summary is sent to Bedrock per request. It is not stored or logged here.
"""

import json
import logging
import threading
from typing import Optional, Sequence

import numpy as np

from jobconnect.bedrock_client import (  # noqa: F401  (BEARER_ENV is re-exported)
    BEARER_ENV,
    BedrockUnavailableError,
    error_code,
    is_setup_error,
    runtime_client,
)
from jobconnect.config import settings
from jobconnect.matching.embeddings import Embedder, EmbeddingModelNotFoundError

NOVA_MODEL_ID = "amazon.nova-2-multimodal-embeddings-v1:0"
TITAN_MODEL_ID = "amazon.titan-embed-text-v2:0"

# Nova accepts up to 8,192 characters of inline text and is told to cut the end if the text
# is still over its token limit. Titan V2 accepts 8,192 tokens or 50,000 characters,
# whichever comes first; at AWS's average of 4.7 characters per English token, 30,000
# characters is about 6,400 tokens, and a text still rejected is retried once at half length.
NOVA_MAX_CHARS = 8_192
MAX_INPUT_CHARS = 30_000
_MIN_RETRY_CHARS = 2_000
NOVA_DIMENSIONS = (256, 384, 1024, 3072)
TITAN_V2_DIMENSIONS = (256, 512, 1024)

# Cosine similarity range mapped to a 0-1 meaning score, per model. Nova's values fall in a
# narrower band than the local model's (fixture resumes vs jobs: median 0.41, best per resume
# 0.54-0.63, against 0.25 and 0.55-0.78 locally). Nova's range sits at the same percentiles
# of that spread as the local model's 0.15-0.70. Tuned on the fixtures, not validated.
# Titan's is a placeholder until it can be measured.
SIMILARITY_RANGES = {
    NOVA_MODEL_ID: (0.33, 0.60),
    TITAN_MODEL_ID: (0.15, 0.70),
}
_DEFAULT_RANGE = (0.15, 0.70)

# Nova embeds stored items and search queries slightly differently.
NOVA_INDEX_PURPOSE = "GENERIC_INDEX"  # job postings
NOVA_QUERY_PURPOSE = "TEXT_RETRIEVAL"  # the resume summary, searched against text only

# Job vectors are computed by scripts/sync_jobs.py, where retries help with throttling. The
# resume vector is computed while a user waits, so it gets a shorter timeout and one retry
# (about 22 seconds at worst instead of about 40); ranking goes on without it if it fails.
# The read timeout stays well above the first call after a start (about 3 seconds).
SYNC_READ_TIMEOUT, SYNC_ATTEMPTS = 10, 3
QUERY_READ_TIMEOUT, QUERY_ATTEMPTS = 8, 2

logger = logging.getLogger("jobconnect.matching")


class BedrockNotConfiguredError(EmbeddingModelNotFoundError):
    """Bedrock cannot be called: boto3, credentials, region, or model access is missing."""


def _setup_message(detail: str) -> str:
    return (
        f"Bedrock embeddings are not available: {detail}. Install the AWS extra "
        '(pip install -e ".[aws]"), configure AWS credentials, set BEDROCK_REGION, and enable '
        "access to the embedding model in the Bedrock console. "
        "Or set EMBEDDING_PROVIDER=local to use the downloaded model."
    )


class BedrockEmbedder(Embedder):
    """Vectors from Amazon Nova Multimodal Embeddings or Titan Text Embeddings V2."""

    def __init__(
        self,
        model_id: Optional[str] = None,
        dimensions: Optional[int] = None,
        region: Optional[str] = None,
        client=None,
    ):
        self.model_id = model_id or settings.bedrock_embedding_model_id
        self.dimensions = dimensions or settings.bedrock_embedding_dimensions
        self.is_nova = self.model_id.startswith("amazon.nova")
        allowed = NOVA_DIMENSIONS if self.is_nova else TITAN_V2_DIMENSIONS
        if self.dimensions not in allowed:
            raise ValueError(f"{self.model_id} supports dimensions {allowed}")
        self.region = region or settings.bedrock_region or settings.aws_region
        # Vectors of different sizes must not be compared, so the size is part of the name
        # that job_embeddings rows are stored under.
        self.name = f"{self.model_id}/{self.dimensions}"
        floor, ceiling = SIMILARITY_RANGES.get(self.model_id, _DEFAULT_RANGE)
        if settings.bedrock_similarity_floor is not None:
            floor = settings.bedrock_similarity_floor
        if settings.bedrock_similarity_ceiling is not None:
            ceiling = settings.bedrock_similarity_ceiling
        if not floor < ceiling:  # a bad override would divide by zero or invert scores
            logger.warning("embedder bad_similarity_range floor=%s ceiling=%s; using defaults",
                           floor, ceiling)
            floor, ceiling = SIMILARITY_RANGES.get(self.model_id, _DEFAULT_RANGE)
        self.similarity_floor, self.similarity_ceiling = floor, ceiling
        # A client passed in (tests) serves both kinds of call
        self._clients = {"sync": client, "query": client}
        self._lock = threading.Lock()

    def _get_client(self, kind: str = "sync"):
        with self._lock:  # boto3's default session is not safe to use from two threads
            if self._clients[kind] is None:
                timeout, attempts = ((QUERY_READ_TIMEOUT, QUERY_ATTEMPTS) if kind == "query"
                                     else (SYNC_READ_TIMEOUT, SYNC_ATTEMPTS))
                try:
                    self._clients[kind] = runtime_client(self.region, read_timeout=timeout,
                                                         max_attempts=attempts)
                except BedrockUnavailableError as e:
                    raise BedrockNotConfiguredError(_setup_message(str(e))) from e
            return self._clients[kind]

    def prepare(self) -> None:
        """Create the Bedrock client (no request is sent, so nothing is charged)."""
        self._get_client("query")

    def _body(self, text: str, purpose: str) -> str:
        if self.is_nova:
            return json.dumps({
                "schemaVersion": "nova-multimodal-embed-v1",
                "taskType": "SINGLE_EMBEDDING",
                "singleEmbeddingParams": {
                    "embeddingPurpose": purpose,
                    "embeddingDimension": self.dimensions,
                    "text": {"truncationMode": "END", "value": text},
                },
            })
        return json.dumps({"inputText": text, "dimensions": self.dimensions, "normalize": True})

    def _embed_one(self, text: str, purpose: str, kind: str = "sync") -> np.ndarray:
        text = text.strip()[: NOVA_MAX_CHARS if self.is_nova else MAX_INPUT_CHARS]
        if not text:  # Bedrock rejects empty input; an empty text matches nothing
            return np.zeros(self.dimensions, dtype=np.float32)
        try:
            return self._invoke(text, purpose, kind)
        except Exception as e:
            if error_code(e) == "ValidationException" and len(text) > _MIN_RETRY_CHARS:
                return self._invoke(text[: len(text) // 2], purpose, kind)
            raise

    def _invoke(self, text: str, purpose: str, kind: str = "sync") -> np.ndarray:
        body = self._body(text, purpose)
        try:
            response = self._get_client(kind).invoke_model(
                modelId=self.model_id,
                body=body,
                contentType="application/json",
                accept="application/json",
            )
        except BedrockNotConfiguredError:
            raise
        except Exception as e:
            if is_setup_error(e):
                raise BedrockNotConfiguredError(_setup_message(error_code(e))) from e
            raise
        payload = json.loads(response["body"].read())
        values = payload["embeddings"][0]["embedding"] if self.is_nova else payload["embedding"]
        vector = np.asarray(values, dtype=np.float32)
        norm = np.linalg.norm(vector)
        return vector / norm if norm else vector

    def _embed_all(self, texts: Sequence[str], purpose: str, kind: str) -> np.ndarray:
        # Both models take one text per request.
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        return np.stack([self._embed_one(t, purpose, kind) for t in texts])

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed_all(texts, NOVA_INDEX_PURPOSE, "sync")

    def embed_query(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed_all(texts, NOVA_QUERY_PURPOSE, "query")
