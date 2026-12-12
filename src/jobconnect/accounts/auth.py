"""
Google sign-in and JobConnect bearer tokens.

The frontend signs the user in with Google Identity Services and sends us the Google ID
token once. We check it with Google's public keys (signature, expiry, issuer, audience = our
client ID) and that the email is verified, then issue our own signed token. Later requests
carry that token in the Authorization header; no cookies are used.
"""

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import jwt

from jobconnect.config import settings

TOKEN_ALGORITHM = "HS256"
TOKEN_ISSUER = "jobconnect"
GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


class AuthError(Exception):
    """The token is missing, invalid, expired, or not for us."""


class GoogleUnavailableError(Exception):
    """Google's signing keys could not be fetched, so no token can be checked right now."""


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: Optional[str]


def verify_google_token(token: str, client_id: Optional[str] = None) -> GoogleIdentity:
    """Check a Google ID token and return who it belongs to."""
    from google.auth import exceptions as google_exceptions
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    client_id = client_id or settings.google_client_id
    if not client_id:
        raise AuthError("GOOGLE_CLIENT_ID is not set")
    if not isinstance(token, str) or token.count(".") != 2:  # not a JWT; no need to ask Google
        raise AuthError("Not a Google ID token")
    try:
        claims = id_token.verify_oauth2_token(token, _google_request(google_requests),
                                              client_id)
    except google_exceptions.TransportError as e:  # Google's keys could not be fetched
        raise GoogleUnavailableError("Could not reach Google") from e
    except (ValueError, google_exceptions.GoogleAuthError) as e:  # bad signature, expired,
        raise AuthError("Google token rejected") from e  # wrong audience or issuer
    return identity_from_claims(claims)


# Google's public signing keys change every few days. They are kept for an hour, so a
# sign-in does not wait on a download from Google each time.
CERTS_CACHE_SECONDS = 3600
_certs_cache: dict = {}
_certs_lock = threading.Lock()


def _google_request(google_requests):
    """An HTTP request function for google-auth that keeps successful GET responses."""
    fetch = google_requests.Request()

    def request(url, method="GET", **kwargs):
        if method != "GET":
            return fetch(url, method=method, **kwargs)
        with _certs_lock:
            cached = _certs_cache.get(url)
            if cached and time.monotonic() - cached[0] < CERTS_CACHE_SECONDS:
                return cached[1]
        response = fetch(url, method=method, **kwargs)
        if response.status == 200:
            with _certs_lock:
                _certs_cache[url] = (time.monotonic(), response)
        return response

    return request


def identity_from_claims(claims: dict) -> GoogleIdentity:
    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise AuthError("Unexpected token issuer")
    if not claims.get("email") or claims.get("email_verified") is not True:
        raise AuthError("Google account email is not verified")
    if not claims.get("sub"):
        raise AuthError("Token has no account id")
    return GoogleIdentity(sub=str(claims["sub"]), email=claims["email"], name=claims.get("name"))


# Tests replace this to avoid calling Google
GoogleVerifier = Callable[[str], GoogleIdentity]


def session_secret_ready() -> bool:
    """True when SESSION_SECRET is long enough to sign tokens."""
    return bool(settings.session_secret) and len(settings.session_secret) >= 32


def _secret(secret: Optional[str]) -> str:
    secret = secret or settings.session_secret
    if not secret or len(secret) < 32:
        raise AuthError("SESSION_SECRET must be set to at least 32 characters")
    return secret


def issue_token(user_id: str, secret: Optional[str] = None,
                days: Optional[int] = None) -> tuple:
    """A signed JobConnect token for the user, and when it expires."""
    expires = datetime.now(timezone.utc) + timedelta(days=days or settings.session_days)
    token = jwt.encode({"sub": user_id, "iss": TOKEN_ISSUER, "exp": expires},
                       _secret(secret), algorithm=TOKEN_ALGORITHM)
    return token, expires


def read_token(token: str, secret: Optional[str] = None) -> str:
    """The user id in a valid JobConnect token."""
    try:
        claims = jwt.decode(token, _secret(secret), algorithms=[TOKEN_ALGORITHM],
                            issuer=TOKEN_ISSUER, options={"require": ["exp", "sub", "iss"]})
    except jwt.PyJWTError as e:
        raise AuthError("Invalid or expired session") from e
    return claims["sub"]
