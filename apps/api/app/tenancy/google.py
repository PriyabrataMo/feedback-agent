"""
Google sign-in, verified on our side.

The Next.js server runs the OAuth code flow and ends up holding a Google ID token. It hands that token
here; nothing about the user is believed until this module has checked the token's signature against
Google's published keys and its claims against what we expect: issued by Google, for our client id, not
expired, for an address Google has verified, and carrying the nonce the login started with.

The verifier is a protocol so tests and local development can stand one in without the network.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Protocol

import httpx
import jwt

from .errors import DomainError, Unauthenticated

JWKS_URL: Final = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS: Final = ("https://accounts.google.com", "accounts.google.com")
# Google rotates its signing keys every few days and publishes the next one in advance.
JWKS_TTL_SECONDS: Final = 3600
# How often an unknown key id may trigger a refetch, so bad tokens cannot make us hammer Google.
JWKS_MIN_REFRESH_SECONDS: Final = 60
INVALID: Final = "invalid_google_token"


@dataclass(frozen=True, slots=True)
class GoogleIdentity:
    sub: str  # Google's stable id for the account; an address can change, this cannot
    email: str
    name: str | None = None
    picture: str | None = None


class GoogleVerifier(Protocol):
    async def verify(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        """The identity the token proves, or Unauthenticated(`invalid_google_token`)."""
        ...


def _clean(value: object, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:max_len] or None


class JwksGoogleVerifier:
    def __init__(
        self,
        client_id: str,
        http: httpx.AsyncClient,
        *,
        jwks_url: str = JWKS_URL,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self._client_id = client_id
        self._http = http
        self._jwks_url = jwks_url
        self._monotonic = monotonic
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None

    async def _fetch(self) -> None:
        try:
            response = await self._http.get(self._jwks_url)
            response.raise_for_status()
            body = response.json()
            keys = body["keys"]
            parsed = {
                k["kid"]: jwt.PyJWK(k).key for k in keys if k.get("kty") == "RSA" and k.get("kid")
            }
        except (httpx.HTTPError, ValueError, KeyError, TypeError, jwt.PyJWTError) as error:
            # Google being unreachable is our outage, not the user's bad credential.
            raise DomainError("google_unavailable", status=503) from error
        self._keys = parsed
        self._fetched_at = self._monotonic()

    async def _key(self, kid: str) -> Any:
        age = None if self._fetched_at is None else self._monotonic() - self._fetched_at
        if age is None or age > JWKS_TTL_SECONDS:
            await self._fetch()
        elif kid not in self._keys and age > JWKS_MIN_REFRESH_SECONDS:
            await self._fetch()
        return self._keys.get(kid)

    async def verify(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        if not isinstance(id_token, str) or not id_token or len(id_token) > 8192 or not nonce:
            raise Unauthenticated(INVALID)
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as error:
            raise Unauthenticated(INVALID) from error
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str):
            raise Unauthenticated(INVALID)
        key = await self._key(kid)
        if key is None:
            raise Unauthenticated(INVALID)
        try:
            claims = jwt.decode(
                id_token,
                key=key,
                algorithms=["RS256"],
                audience=self._client_id,
                issuer=list(ISSUERS),
                leeway=30,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as error:
            raise Unauthenticated(INVALID) from error
        sub = claims.get("sub")
        email = _clean(claims.get("email"), 254)
        if not isinstance(sub, str) or not sub or len(sub) > 64 or email is None:
            raise Unauthenticated(INVALID)
        if claims.get("email_verified") is not True:
            raise Unauthenticated("google_email_unverified")
        if claims.get("nonce") != nonce:
            raise Unauthenticated(INVALID)
        picture = _clean(claims.get("picture"), 2048)
        if picture is not None and not picture.startswith("https://"):
            picture = None
        return GoogleIdentity(sub, email, _clean(claims.get("name"), 120), picture)
