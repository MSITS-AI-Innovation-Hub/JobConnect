"""
Tests for the FastAPI application endpoints.
"""

from fastapi.testclient import TestClient

from jobconnect import __version__
from jobconnect.api.app import app

client = TestClient(app)


def test_health_endpoint():
    """Health check returns status, version, and a timezone-aware timestamp."""
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["version"] == __version__
    assert body["timestamp"].endswith(("Z", "+00:00"))


def test_root_endpoint():
    """Root returns basic API information."""
    response = client.get("/")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "JobConnect API"
    assert body["docs_url"] == "/docs"
