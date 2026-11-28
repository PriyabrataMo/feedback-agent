"""
Bearer secrets: dashboard sign-in tokens, API tokens, per-session tokens, invite tokens, SDK public keys.

A token is `<kind>_<43 url-safe chars>`: 256 random bits. Only its SHA-256 is stored, so a leaked
database cannot be replayed. A plain fast hash is right here because the secret is already random:
there is nothing to brute-force, unlike a password (passwords.py). The hash is also the lookup key,
so verifying a token is one indexed read with no timing difference to exploit.

The public key (`pk_...`) is the exception: it is meant to be pasted into a web page, so it is stored
as is. It names a project; it proves nothing alone. The Origin check and (for a session) the session
token are what authorise a request.
"""

import hashlib
import re
import secrets
from typing import Final

DASHBOARD: Final = "dbt"
SESSION: Final = "sst"
INVITE: Final = "ivt"
API: Final = "sbp"  # a machine's credential: org-scoped, with scopes (app/tenancy/api_tokens.py)
SHARE: Final = (
    "shl"  # the secret in a share link: read-only access to one session (app/tenancy/shares.py)
)

_BODY: Final = r"[A-Za-z0-9_-]{43}"
_SHAPES: Final = {
    kind: re.compile(rf"^{kind}_{_BODY}$") for kind in (DASHBOARD, SESSION, INVITE, API, SHARE)
}
_PUBLIC_KEY: Final = re.compile(r"^pk_[A-Za-z0-9_-]{6,64}$")


def _shape(kind: str) -> re.Pattern[str]:
    try:
        return _SHAPES[kind]
    except KeyError:
        raise ValueError(f"unknown token kind {kind!r}") from None


def new_token(kind: str) -> str:
    _shape(kind)
    return f"{kind}_{secrets.token_urlsafe(32)}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def well_formed(kind: str, value: object) -> bool:
    """
    Cheap shape check done before any hashing or database read, so garbage and oversized input
    are turned away at the door without a query.
    """
    return isinstance(value, str) and _shape(kind).fullmatch(value) is not None


def new_public_key() -> str:
    return f"pk_{secrets.token_urlsafe(18)}"


def public_key_well_formed(value: object) -> bool:
    return isinstance(value, str) and _PUBLIC_KEY.fullmatch(value) is not None
