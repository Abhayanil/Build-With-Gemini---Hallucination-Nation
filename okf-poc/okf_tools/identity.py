"""Who is making a request.

OKF_AUTH chooses:
  none (default)  no sign-in. The requester is whatever name the person types; it is a
                  label on the pull request, not an identity.
  iap             the service runs behind Identity-Aware Proxy. Every request must carry
                  IAP's signed assertion in `x-goog-iap-jwt-assertion`. Its signature
                  (ES256, Google's published keys), audience (OKF_IAP_AUDIENCE), issuer and
                  expiry are checked, and the requester is the email in it. A request
                  without a valid assertion is refused.

The plain `x-goog-authenticated-user-email` header is never read: anything that can reach
the service directly can set it. Only the signed assertion is trusted.

Verification uses google-auth with `cryptography` (the `server` extra), the libraries
Google documents for this. If OKF_AUTH=iap and a library or the audience is missing, every
request is refused rather than let through.

Checked offline against tokens signed with a test key. Not checked against a real IAP.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable, Mapping

IAP_HEADER = "x-goog-iap-jwt-assertion"
IAP_ISSUER = "https://cloud.google.com/iap"
IAP_KEYS_URL = "https://www.gstatic.com/iap/verify/public_key"


class AuthError(Exception):
    """The request did not prove who it is from (answer 401)."""


class AuthUnavailable(Exception):
    """Sign-in is required but cannot be checked on this server (answer 503)."""


@dataclass(frozen=True)
class Identity:
    email: str
    subject: str


def fetch_keys() -> dict:
    """Google's public keys for IAP assertions: key id -> PEM. Tests replace this."""
    with urllib.request.urlopen(IAP_KEYS_URL, timeout=10) as r:
        return json.loads(r.read())


class IapVerifier:
    """Verifies IAP assertions for one audience. Keys are fetched once and again when an
    unknown key id appears (Google rotates them), at most once a minute."""

    def __init__(self, audience: str, keys: Callable[[], dict] | None = None,
                 now: Callable[[], float] = time.time) -> None:
        if not audience:
            raise AuthUnavailable("OKF_IAP_AUDIENCE is not set")
        self._audience, self._fetch, self._now = audience, keys, now
        self._keys: dict[str, str] = {}
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    def _key(self, kid: str) -> str | None:
        with self._lock:
            if kid not in self._keys and self._now() - self._fetched_at >= 60:
                try:
                    keys = (self._fetch or fetch_keys)()
                except Exception as e:
                    raise AuthUnavailable("could not fetch the IAP public keys") from e
                self._keys = {str(k): str(v) for k, v in keys.items()}
                self._fetched_at = self._now()
            return self._keys.get(kid)

    def verify(self, assertion: str) -> Identity:
        try:
            from google.auth import exceptions, jwt
            from google.auth.crypt import es256  # noqa: F401  needs the cryptography package
        except ImportError as e:
            raise AuthUnavailable("google-auth and cryptography are not installed") from e
        try:
            header = jwt.decode_header(assertion)
            # The header is read only to pick the key. The algorithm must be the one IAP
            # uses, so a token cannot choose a weaker one.
            if header.get("alg") != "ES256" or not header.get("kid"):
                raise AuthError("not an ES256 assertion with a key id")
            pem = self._key(str(header["kid"]))
            if pem is None:
                raise AuthError("signed by an unknown key")
            # Checks the signature, that it has not expired and the audience.
            claims = jwt.decode(assertion, certs={header["kid"]: pem}, audience=self._audience,
                                clock_skew_in_seconds=30)
        except (ValueError, exceptions.GoogleAuthError) as e:
            raise AuthError("invalid IAP assertion") from e
        if claims.get("iss") != IAP_ISSUER:
            raise AuthError("the assertion was not issued by IAP")
        email, subject = claims.get("email"), claims.get("sub")
        if not isinstance(email, str) or "@" not in email or not subject:
            raise AuthError("the IAP assertion has no email")
        return Identity(email=email.lower(), subject=str(subject))


_verifier: IapVerifier | None = None


def mode() -> str:
    value = (os.getenv("OKF_AUTH") or "none").strip().lower()
    if value not in ("none", "iap"):
        raise AuthUnavailable(f"OKF_AUTH must be none or iap, not {value!r}")
    return value


def reset() -> None:
    """Forget the cached verifier (settings changed; used by tests)."""
    global _verifier
    _verifier = None


def identify(headers: Mapping[str, str]) -> Identity | None:
    """The verified caller, or None when sign-in is off. Raises AuthError / AuthUnavailable."""
    global _verifier
    if mode() == "none":
        return None
    assertion = headers.get(IAP_HEADER)
    if not assertion:
        raise AuthError("this service must be reached through Identity-Aware Proxy")
    if _verifier is None:
        _verifier = IapVerifier(os.getenv("OKF_IAP_AUDIENCE", ""))
    return _verifier.verify(assertion)
