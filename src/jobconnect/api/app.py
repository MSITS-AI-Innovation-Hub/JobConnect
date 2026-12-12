"""
FastAPI application for JobConnect.
"""

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from jobconnect import __version__
from jobconnect.api.account_routes import router as account_router
from jobconnect.api.builder_routes import router as builder_router
from jobconnect.api.recommendation_routes import router as recommendation_router
from jobconnect.api.routes import router
from jobconnect.api.schemas import HealthResponse
from jobconnect.api.services import build_services
from jobconnect.config import settings
from jobconnect.observability.log_config import configure_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Build the database, ranker, and occupation matcher once, before serving requests."""
    configure_logging()
    if "*" in settings.cors_origins:
        logging.getLogger("jobconnect.api").warning(
            "startup CORS allows any origin; set CORS_ALLOW_ORIGINS for deployment")
    app.state.services = build_services()
    yield


# Create FastAPI app
app = FastAPI(
    title="JobConnect API",
    description="AI-assisted job recommendation system for Mississippi Works/MDES",
    version=__version__,
    lifespan=lifespan,
)


class RequestSizeLimit:
    """
    Reject a request body larger than the resume size limit plus room for the form fields,
    before it is read. Without this, the whole upload is received (and spooled to disk)
    before the route can check the file's size.
    """

    class TooLargeError(Exception):
        pass

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def _reject(self, send) -> None:
        body = json.dumps({"detail": {
            "code": "request_too_large",
            "message": f"The request is larger than {settings.max_resume_size_mb} MB.",
        }}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None:
            try:
                too_large = int(length) > self.max_bytes
            except ValueError:
                too_large = True
            if too_large:
                return await self._reject(send)

        # A body sent without a length is counted as it arrives
        received, started = 0, False

        async def counted_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise self.TooLargeError()
            return message

        async def tracked_send(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except self.TooLargeError:
            if not started:
                await self._reject(send)


# Recommendation responses carry full job descriptions; compressed they are several times
# smaller on a phone connection
app.add_middleware(GZipMiddleware, minimum_size=1000)

# One extra megabyte covers the multipart form around the file
app.add_middleware(RequestSizeLimit,
                   max_bytes=(settings.max_resume_size_mb + 1) * 1024 * 1024)

# Browsers may call the API only from CORS_ALLOW_ORIGINS. Signed-in requests carry a bearer
# token in the Authorization header, not cookies, so credentials are not allowed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
    # The site reads the download's file name (resume builder, stored resume)
    expose_headers=["Content-Disposition"],
)

app.include_router(router)
app.include_router(recommendation_router)
app.include_router(account_router)
app.include_router(builder_router)


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """
    Health check endpoint.

    Returns basic system status and version information.
    """
    return HealthResponse(
        status="healthy",
        timestamp=datetime.now(timezone.utc),
        version=__version__,
    )


@app.get("/")
async def root():
    """Root endpoint with basic API information."""
    return {
        "name": "JobConnect API",
        "version": __version__,
        "description": "AI-assisted job recommendation system",
        "docs_url": "/docs",
    }
