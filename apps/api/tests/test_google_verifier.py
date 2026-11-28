"""
Google ID tokens are believed only when Google signed them, for us, recently, for a verified address,
and for the login that asked. Each test forges one way a token can be wrong.
"""

import json
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.tenancy.errors import DomainError, Unauthenticated
from app.tenancy.google import JWKS_URL, JwksGoogleVerifier

CLIENT_ID = "client-id.apps.googleusercontent.com"
NOW = 1_800_000_000
GOOGLE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**jwk, "kid": kid, "alg": "RS256", "use": "sig"}


class Google:
    """Google's key endpoint: counts fetches, can rotate its keys and can be down."""

    def __init__(self) -> None:
        self.keys = [_jwk(GOOGLE_KEY, "k1")]
        self.fetches = 0
        self.down = False
        self.clock = [0.0]

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == JWKS_URL
        self.fetches += 1
        return httpx.Response(503) if self.down else httpx.Response(200, json={"keys": self.keys})

    def verifier(self) -> JwksGoogleVerifier:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        return JwksGoogleVerifier(CLIENT_ID, http, monotonic=lambda: self.clock[0])


def token(
    key: rsa.RSAPrivateKey = GOOGLE_KEY, kid: str = "k1", alg: str = "RS256", **over: Any
) -> str:
    import time

    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "1085",
        "email": "ada@example.com",
        "email_verified": True,
        "name": "Ada Lovelace",
        "picture": "https://lh3.googleusercontent.com/a/ada",
        "nonce": "n-1",
        "iat": now,
        "exp": now + 600,
    }
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


async def test_a_token_google_signed_for_us_is_believed() -> None:
    google = Google()
    verifier = google.verifier()
    who = await verifier.verify(token(), nonce="n-1")
    assert (who.sub, who.email, who.name) == ("1085", "ada@example.com", "Ada Lovelace")
    assert who.picture == "https://lh3.googleusercontent.com/a/ada"
    await verifier.verify(token(iss="accounts.google.com"), nonce="n-1")
    assert google.fetches == 1  # the keys are fetched once and remembered


@pytest.mark.parametrize(
    "forged",
    [
        {"aud": "someone-else.apps.googleusercontent.com"},
        {"iss": "https://accounts.evil.example"},
        {"exp": 1_000_000_000},
        {"nonce": "another-login"},
        {"nonce": None},
        {"sub": None},
        {"email": None},
        {"key": OTHER_KEY},
        {"kid": "unknown"},
    ],
    ids=lambda f: next(iter(f)) + "-" + str(next(iter(f.values())))[:12],
)
async def test_a_token_that_is_wrong_in_any_one_way_is_refused(forged: dict[str, Any]) -> None:
    with pytest.raises(Unauthenticated) as refused:
        await Google().verifier().verify(token(**forged), nonce="n-1")
    assert refused.value.code == "invalid_google_token"


async def test_garbage_and_other_algorithms_are_refused() -> None:
    verifier = Google().verifier()
    hs256 = jwt.encode({"sub": "1"}, "secret-secret-secret-secret-secret", headers={"kid": "k1"})
    for bad in ("", "not.a.jwt", "x" * 9000, hs256):
        with pytest.raises(Unauthenticated):
            await verifier.verify(bad, nonce="n-1")
    with pytest.raises(Unauthenticated):
        await verifier.verify(token(), nonce="")


async def test_an_unverified_address_is_named_as_such() -> None:
    with pytest.raises(Unauthenticated) as refused:
        await Google().verifier().verify(token(email_verified=False), nonce="n-1")
    assert refused.value.code == "google_email_unverified"


async def test_an_unsafe_picture_is_dropped_not_fatal() -> None:
    who = await Google().verifier().verify(token(picture="javascript:alert(1)"), nonce="n-1")
    assert who.picture is None


async def test_rotated_keys_are_picked_up_but_unknown_ids_cannot_hammer_google() -> None:
    google = Google()
    verifier = google.verifier()
    await verifier.verify(token(), nonce="n-1")
    google.keys = [_jwk(OTHER_KEY, "k2")]
    with pytest.raises(Unauthenticated):  # too soon after the last fetch to ask again
        await verifier.verify(token(OTHER_KEY, "k2"), nonce="n-1")
    assert google.fetches == 1
    google.clock[0] = 61
    await verifier.verify(token(OTHER_KEY, "k2"), nonce="n-1")
    assert google.fetches == 2
    google.clock[0] = 61 + 3601
    with pytest.raises(Unauthenticated):  # the old key is gone once the set is refreshed
        await verifier.verify(token(), nonce="n-1")
    assert google.fetches == 3


async def test_google_being_down_is_our_outage_not_a_bad_credential() -> None:
    google = Google()
    google.down = True
    with pytest.raises(DomainError) as outage:
        await google.verifier().verify(token(), nonce="n-1")
    assert (outage.value.code, outage.value.status) == ("google_unavailable", 503)
