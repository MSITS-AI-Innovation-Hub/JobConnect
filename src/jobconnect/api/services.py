"""
Shared objects the API needs on every request: the job database, the ranker, and the
occupation matcher.

They are built once when the server starts (see app.py) and reused. A missing embedding
model, Bedrock key, or O*NET catalog does not stop the server: it is recorded in
startup_warnings, and requests are answered with less evidence plus a warning.
"""

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional

from fastapi import Request

from jobconnect.config import settings
from jobconnect.jobs.repository import JobRepository
from jobconnect.matching.embeddings import EmbeddingModelNotFoundError, get_embedder
from jobconnect.matching.rank import JobRecommender
from jobconnect.matching.requirements import warm_requirements_cache
from jobconnect.occupations.occupation_search import OccupationMatcher, get_matcher
from jobconnect.occupations.onet_loader import CatalogNotFoundError

logger = logging.getLogger("jobconnect.api")


@dataclass
class Services:
    repository: JobRepository
    recommender: JobRecommender
    matcher: Optional[OccupationMatcher] = None
    startup_warnings: List[str] = field(default_factory=list)
    # Set only when ACCOUNTS_ENABLED is true (docs/ACCOUNTS_PLAN.md)
    accounts: Optional[Any] = None
    file_store: Optional[Any] = None
    google_verifier: Optional[Callable] = None


def build_accounts(repository: JobRepository, warnings: List[str]):
    """The account database, file store, and Google check, or Nones if accounts are off."""
    if not settings.accounts_enabled:
        return None, None, None
    from jobconnect.accounts.auth import verify_google_token
    from jobconnect.accounts.file_store import get_file_store
    from jobconnect.accounts.repository import AccountRepository

    missing = [name for name, value in (("GOOGLE_CLIENT_ID", settings.google_client_id),
                                        ("SESSION_SECRET", settings.session_secret))
               if not value]
    if missing:
        warnings.append(f"Accounts are on but {' and '.join(missing)} is not set; "
                        "sign-in will fail.")
    return AccountRepository(repository.engine), get_file_store(), verify_google_token


def build_services(database_url: Optional[str] = None) -> Services:
    """Open the database, choose the embedder, and load the occupation catalog."""
    warnings = []
    repository = JobRepository.from_url(database_url)

    embedder = get_embedder()
    try:
        # Load the local model or create the Bedrock client now, not on the first request.
        # No embedding is requested, so an expired key only shows up per request.
        embedder.prepare()
    except EmbeddingModelNotFoundError as e:
        logger.warning("startup embedder_unavailable model=%s error=%s",
                       embedder.name, type(e).__name__)
        warnings.append(f"The embedding model ({embedder.name}) is not available; "
                        "recommendations will not include the meaning score.")

    try:
        matcher = get_matcher()
    except CatalogNotFoundError:
        matcher = None
        warnings.append("The O*NET catalog is not downloaded; occupation matching is off.")

    accounts, file_store, google_verifier = build_accounts(repository, warnings)

    # Read each job's requirements now so the first requests do not pay for it
    warm_requirements_cache(repository.search(None, limit=None))

    for warning in warnings:
        logger.warning("startup %s", warning)
    return Services(
        repository=repository,
        recommender=JobRecommender(repository, embedder, refresh_missing=False),
        matcher=matcher,
        startup_warnings=warnings,
        accounts=accounts,
        file_store=file_store,
        google_verifier=google_verifier,
    )


_lock = threading.Lock()


def get_services(request: Request) -> Services:
    """FastAPI dependency. Builds the services on first use if startup did not."""
    services = getattr(request.app.state, "services", None)
    if services is None:
        with _lock:
            services = getattr(request.app.state, "services", None)
            if services is None:
                services = build_services()
                request.app.state.services = services
    return services
