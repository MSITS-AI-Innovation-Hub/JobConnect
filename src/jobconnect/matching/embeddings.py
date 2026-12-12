"""
Text embeddings for semantic similarity between a resume and job postings.

Job vectors are computed once per posting text and stored in the job_embeddings table.
The resume vector is computed per request and never stored or logged.

The default model (all-MiniLM-L6-v2) is downloaded once with scripts/download_model.py and
then loaded from the local cache only, so a request never triggers a download. Setting
EMBEDDING_PROVIDER=bedrock uses Amazon Nova or Titan on Bedrock instead (see bedrock_embedder.py).
Vectors are stored per model name, so switching providers recomputes job vectors.
"""

import hashlib
import re
import zlib
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np
from sqlalchemy import func, or_, select

from jobconnect.api.schemas import CandidateProfile, JobPosting
from jobconnect.config import settings
from jobconnect.jobs.models import ACTIVE, JobEmbedding, JobRow
from jobconnect.jobs.repository import JobRepository, to_posting


class EmbeddingModelNotFoundError(RuntimeError):
    """The embedding model cannot be used (not downloaded, or the service is not set up)."""


class Embedder(ABC):
    """Turns texts into unit-length vectors."""

    name: str = ""
    # Cosine similarity is mapped linearly to a 0-1 score: at or below the floor is 0, at or
    # above the ceiling is 1. Fixed per model so scores are reproducible across requests.
    similarity_floor: float = 0.0
    similarity_ceiling: float = 1.0

    @abstractmethod
    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Return an (n, d) float32 array of unit-length vectors for stored items (jobs)."""

    def embed_query(self, texts: Sequence[str]) -> np.ndarray:
        """Vectors for search queries (the resume); same as embed unless a model differs."""
        return self.embed(texts)

    def prepare(self) -> None:
        """Load the model or open the connection now (at server start), without cost."""

    def to_score(self, cosine: float) -> float:
        span = self.similarity_ceiling - self.similarity_floor
        return float(min(1.0, max(0.0, (cosine - self.similarity_floor) / span)))


class SentenceTransformerEmbedder(Embedder):
    """A local sentence-transformers model (default: all-MiniLM-L6-v2)."""

    # Chosen from the spread of resume-to-job similarities on the fixture data (median about
    # 0.26; the best match for each fixture resume 0.55-0.78). Not a validated calibration.
    similarity_floor = 0.15
    similarity_ceiling = 0.70

    def __init__(self, model_name: Optional[str] = None):
        self.name = model_name or settings.embedding_model
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                # heavy import, load lazily; not installed in the AWS image
                from sentence_transformers import SentenceTransformer
            except ImportError as e:
                raise EmbeddingModelNotFoundError(
                    "sentence-transformers is not installed. "
                    'Run: pip install -e ".[local]", or set EMBEDDING_PROVIDER=bedrock'
                ) from e

            try:
                self._model = SentenceTransformer(self.name, local_files_only=True)
            except Exception as e:  # missing from the local cache
                raise EmbeddingModelNotFoundError(
                    f"Embedding model '{self.name}' is not downloaded. "
                    "Run: python scripts/download_model.py"
                ) from e
        return self._model

    def prepare(self) -> None:
        self._load()

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        vectors = self._load().encode(
            list(texts), normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False
        )
        return np.asarray(vectors, dtype=np.float32)


_WORD_RE = re.compile(r"[a-z0-9+#]+")
_STOP = {"a", "an", "and", "the", "of", "to", "in", "for", "with", "on", "or", "is", "are",
         "be", "as", "by", "at", "our", "you", "will", "we", "this", "that", "your"}


class HashingEmbedder(Embedder):
    """
    Deterministic bag-of-words vectors with no model download.

    Used in tests and as a fallback; it only rewards shared words, unlike a real model.
    """

    name = "hashing-bow-v1"
    similarity_floor = 0.0
    similarity_ceiling = 0.5

    def __init__(self, dimensions: int = 1024):
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        matrix = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in _WORD_RE.findall(text.lower()):
                if word not in _STOP:
                    matrix[row, zlib.crc32(word.encode()) % self.dimensions] += 1.0
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return matrix / norms


PROVIDERS = ("local", "bedrock", "hashing")


def get_embedder(provider: Optional[str] = None) -> Embedder:
    """The embedder for a provider name (default: the EMBEDDING_PROVIDER setting)."""
    provider = (provider or settings.embedding_provider).lower()
    if provider == "local":
        return SentenceTransformerEmbedder()
    if provider == "bedrock":
        from jobconnect.matching.bedrock_embedder import BedrockEmbedder  # optional boto3

        return BedrockEmbedder()
    if provider == "hashing":
        return HashingEmbedder()
    raise ValueError(f"Unknown embedding provider {provider!r}; expected one of {PROVIDERS}")


def job_text(job: JobPosting) -> str:
    """The posting text that is embedded."""
    parts = [job.title, job.description or "", job.requirements or ""]
    return "\n".join(p for p in parts if p)


def profile_text(profile: CandidateProfile) -> str:
    """A short text summary of the resume profile to embed."""
    parts = []
    titles = [e.title for e in profile.experience if e.title]
    if titles:
        parts.append("Job titles: " + ", ".join(titles) + ".")
    if profile.skills:
        parts.append("Skills: " + ", ".join(profile.skills) + ".")
    degrees = [
        f"{e.degree} in {e.field}" if e.field else e.degree
        for e in profile.education if e.degree
    ]
    if degrees:
        parts.append("Education: " + ", ".join(degrees) + ".")
    if profile.certifications:
        parts.append("Certifications: " + ", ".join(profile.certifications) + ".")
    return "\n".join(parts)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def refresh_job_embeddings(
    repository: JobRepository, embedder: Embedder, batch_size: int = 64
) -> int:
    """
    Compute vectors for active jobs whose text changed or that have none for this model.

    Clears the job's embedding_stale flag once its vector is current. Commits after every
    batch, so vectors already computed are kept if a later batch fails. Returns the number
    of vectors computed.
    """
    now = datetime.now(timezone.utc)
    with repository.session() as session:
        rows = session.scalars(select(JobRow).where(JobRow.status == ACTIVE)).all()
        stored = {
            e.job_id: e.text_hash
            for e in session.scalars(
                select(JobEmbedding).where(JobEmbedding.model == embedder.name)
            )
        }
        pending = []
        for row in rows:
            text = job_text(to_posting(row))
            digest = _hash(text)
            if stored.get(row.id) == digest:
                row.embedding_stale = False
            else:
                pending.append((row, text, digest))

        for start in range(0, len(pending), batch_size):
            batch = pending[start:start + batch_size]
            vectors = embedder.embed([text for _, text, _ in batch])
            for (row, _, digest), vector in zip(batch, vectors):
                session.merge(
                    JobEmbedding(
                        job_id=row.id,
                        model=embedder.name,
                        text_hash=digest,
                        dimensions=int(vector.shape[0]),
                        vector=np.asarray(vector, dtype=np.float32).tobytes(),
                        computed_at=now,
                    )
                )
                row.embedding_stale = False
            session.commit()
        session.commit()
    return len(pending)


def load_job_vectors(
    repository: JobRepository, embedder: Embedder, job_ids: Iterable[str]
) -> Dict[str, np.ndarray]:
    """Stored vectors for these jobs and this model (jobs without one are left out)."""
    wanted = set(job_ids)
    if not wanted:
        return {}
    # A job whose text changed since its vector was computed is left out (scored without the
    # meaning score) until scripts/sync_jobs.py computes a new one. All of this model's
    # vectors are read and filtered here, instead of one SQL parameter per job id.
    with repository.session() as session:
        rows = session.execute(
            select(JobEmbedding.job_id, JobEmbedding.vector)
            .join(JobRow, JobRow.id == JobEmbedding.job_id)
            .where(JobEmbedding.model == embedder.name, JobRow.embedding_stale.is_(False))
        ).all()
        return {job_id: np.frombuffer(vector, dtype=np.float32)
                for job_id, vector in rows if job_id in wanted}


def count_without_vectors(repository: JobRepository, embedder: Embedder) -> int:
    """Active jobs with no current vector for this model, counted in the database."""
    has_vector = (
        select(JobEmbedding.job_id)
        .where(JobEmbedding.job_id == JobRow.id, JobEmbedding.model == embedder.name)
        .exists()
    )
    stmt = select(func.count()).select_from(JobRow).where(
        JobRow.status == ACTIVE, or_(JobRow.embedding_stale, ~has_vector)
    )
    with repository.session() as session:
        return session.scalar(stmt) or 0


def cosine(profile_vector: np.ndarray, job_vectors: List[np.ndarray]) -> np.ndarray:
    """Cosine similarity of one unit vector against several unit vectors."""
    if not job_vectors:
        return np.zeros(0, dtype=np.float32)
    return np.stack(job_vectors) @ profile_vector
