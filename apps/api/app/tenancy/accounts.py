"""
User accounts and dashboard sign-in.

There are no passwords to sign in with: a user is whoever Google says they are (app/tenancy/google.py).
The first sign-in creates the account; later ones find it by Google's stable subject id, so a changed
address does not orphan it. An account that already exists under the same verified address (created by
an invite or by the operator) is linked instead of duplicated.

Signing in mints a dashboard token: random, shown once, stored only as a hash, dead after a week.
"""

import asyncio
import hmac
import re
import time
from typing import Any, Final, cast

from ..db import DuplicateKey
from ..ratelimit import address_key
from ..state import Services
from . import tokens
from .dashboard_auth import API_TOKEN_ROLE_CAP, SESSION_LIFETIME, Actor, rank
from .errors import DomainError, Forbidden, Invalid, NotFound, RateLimited, Unauthenticated
from .google import GoogleIdentity
from .ids import new_id

_EMAIL: Final = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s.]{2,}$")
_ASCII_LOWER: Final = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
MAX_ORGS_SHOWN: Final = 100


def email_key(email: str) -> str:
    """
    The form an address is matched by. Lowercases ASCII only, because that is what the database's
    validator computes (`$toLower`) and the two must agree on every address.
    """
    return email.translate(_ASCII_LOWER)


def check_email(value: object) -> str:
    if not isinstance(value, str):
        raise Invalid("invalid_email")
    email = value.strip()
    if len(email) > 254 or _EMAIL.fullmatch(email) is None:
        raise Invalid("invalid_email")
    return email


def check_name(value: object, *, code: str = "invalid_name", max_len: int = 120) -> str:
    if not isinstance(value, str):
        raise Invalid(code)
    name = " ".join(value.split())
    if not name or len(name) > max_len:
        raise Invalid(code)
    return name


def user_view(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["_id"],
        "email": user["email"],
        "name": user.get("name"),
        "pictureUrl": user.get("picture_url"),
    }


async def _issue_token(services: Services, user_id: str) -> str:
    token = tokens.new_token(tokens.DASHBOARD)
    now = services.clock.now()
    identity = services.mongo.identity()
    await identity.coll("auth_tokens").insert_one(
        {
            "_id": tokens.hash_token(token),
            "user_id": user_id,
            "kind": "dashboard",
            "created_at": now,
            "expires_at": now + SESSION_LIFETIME,
        }
    )
    await identity.coll("users").update_one({"_id": user_id}, {"$set": {"last_login_at": now}})
    return token


async def _find_or_create(
    services: Services, who: GoogleIdentity | None, email: str, name: str | None
) -> dict[str, Any]:
    users = services.mongo.identity().coll("users")
    now = services.clock.now()
    key = email_key(email)
    for _ in range(2):
        user = await users.find_one({"google_sub": who.sub}) if who else None
        if user is None:
            user = await users.find_one({"email_lc": key})
            if user is not None and who is not None:
                if user.get("google_sub") not in (None, who.sub):
                    # The address now belongs to a different Google account than the one that owns
                    # this user. Do not hand the account over on the strength of an address.
                    raise Forbidden("account_conflict")
                await users.update_one(
                    {"_id": user["_id"]}, {"$set": {"google_sub": who.sub, "updated_at": now}}
                )
        if user is not None:
            patch: dict[str, Any] = {}
            if who is not None:
                if who.name and user.get("name") != who.name:
                    patch["name"] = who.name
                if who.picture and user.get("picture_url") != who.picture:
                    patch["picture_url"] = who.picture
            if patch:
                await users.update_one({"_id": user["_id"]}, {"$set": {**patch, "updated_at": now}})
            return {**user, **patch}
        doc: dict[str, Any] = {
            "_id": new_id("usr"),
            "email": email,
            "email_lc": key,
            "status": "active",
            "created_at": now,
            "updated_at": now,
        }
        if name:
            doc["name"] = name
        if who is not None:
            doc["google_sub"] = who.sub
            if who.picture:
                doc["picture_url"] = who.picture
        try:
            await users.insert_one(doc)
        except DuplicateKey:
            continue  # two sign-ins for one new account raced; the loser finds the winner's row
        return doc
    raise DomainError("conflict", status=409)


async def find_or_create(services: Services, email: str) -> dict[str, Any]:
    """The user with this address, made if there is none: an operator's command (`demo-setup`) names its owner."""
    return await _find_or_create(services, None, email, None)


async def sign_in_google(
    services: Services, id_token: object, nonce: object
) -> tuple[str, dict[str, Any]]:
    if services.google is None:
        raise DomainError("google_not_configured", status=503)
    if not isinstance(id_token, str) or not isinstance(nonce, str):
        raise Invalid()
    who = await services.google.verify(id_token, nonce=nonce)
    user = await _find_or_create(services, who, who.email, who.name)
    if user.get("status") != "active":
        raise Forbidden("account_disabled")
    return await _issue_token(services, user["_id"]), user_view(user)


async def sign_in_dev(
    services: Services, email: object, name: object = None
) -> tuple[str, dict[str, Any]]:
    """Sign in as any address without Google. Exists only outside production, for local work and demos."""
    if services.settings.is_production:
        raise NotFound()
    address = check_email(email)
    user = await _find_or_create(
        services, None, address, check_name(name) if name not in (None, "") else None
    )
    if user.get("status") != "active":
        raise Forbidden("account_disabled")
    return await _issue_token(services, user["_id"]), user_view(user)


_DEMO_WINDOW: Final = 60.0
_DEMO_ATTEMPTS: Final = 5  # failures per client address; there is no limit across addresses
_DEMO_TRACKED: Final = (
    10_000  # failures remembered at most. Each one cost a password hash, which is rate-bound.
)
_demo_failures: list[tuple[float, str]] = []  # (when, address key), oldest first


async def sign_in_demo(
    services: Services, email: object, password: object, client: str = ""
) -> tuple[str, dict[str, Any]]:
    """
    The one demo account: on only when DEMO_LOGIN_EMAIL and DEMO_LOGIN_PASSWORD_HASH are both set.

    `client` is the visitor's address. The login form posts through the Next.js server, which passes the
    address Caddy saw on in `X-Forwarded-For`; uvicorn trusts that header (FORWARDED_ALLOW_IPS) and reports it
    as the request's client. That is safe because port 8000 is not published: the only callers are Caddy, which
    replaces whatever a browser sent with the connecting address, and the web container. Without it every
    browser would share one address, and five wrong passwords a minute would lock the account for everyone.
    """
    settings = services.settings
    if not settings.demo_login_enabled:
        raise NotFound()
    # Only failures count, per client address, so a stranger cannot lock the real user out.
    now = time.monotonic()
    address = address_key(client)
    _demo_failures[:] = [f for f in _demo_failures if now - f[0] < _DEMO_WINDOW]
    if sum(1 for f in _demo_failures if f[1] == address) >= _DEMO_ATTEMPTS:
        raise RateLimited("rate_limited", retry_after=int(_DEMO_WINDOW))
    demo_email = cast(str, settings.demo_login_email)
    given = email_key(email.strip()) if isinstance(email, str) else ""
    email_ok = hmac.compare_digest(given.encode("utf-8", "replace"), email_key(demo_email).encode())
    # The hash is always checked, so timing does not tell a wrong address from a wrong password.
    password_ok = await services.hasher.verify(
        password if isinstance(password, str) else "", settings.demo_login_password_hash
    )
    if not (email_ok and password_ok):
        _demo_failures.append((now, address))
        del _demo_failures[:-_DEMO_TRACKED]
        raise Unauthenticated("invalid_credentials")
    user = await _find_or_create(services, None, check_email(demo_email), "Demo")
    if user.get("status") != "active":
        raise Forbidden("account_disabled")
    return await _issue_token(services, user["_id"]), user_view(user)


async def sign_out(services: Services, actor: Actor) -> None:
    await services.mongo.identity().coll("auth_tokens").delete_one({"_id": actor.token_id})


async def me(services: Services, actor: Actor) -> dict[str, Any]:
    """Who the credential is. An API token is one org's, so only that org is listed, and the token is described."""
    grant = actor.api_token
    system = services.mongo.system("my_memberships")
    memberships = await system.coll("memberships").find(
        {"user_id": actor.user_id}, limit=MAX_ORGS_SHOWN, sort=[("created_at", 1)]
    )
    orgs: list[dict[str, Any]] = []
    mine = [m for m in memberships if grant is None or m["org_id"] == grant.org_id]
    # One round trip for all the org rows, not one each.
    rows = await asyncio.gather(*(system.coll("orgs").find_one({"_id": m["org_id"]}) for m in mine))
    for membership, org in zip(mine, rows, strict=True):
        if org is None or org.get("status") == "deleting":
            continue
        role = membership["role"]
        if grant is not None and rank(role) > rank(API_TOKEN_ROLE_CAP):
            role = API_TOKEN_ROLE_CAP  # what the token can act as, the same as `org_access` allows
        orgs.append(
            {
                "id": org["_id"],
                "name": org["name"],
                "slug": org["slug"],
                "status": org["status"],
                "role": role,
            }
        )
    answer: dict[str, Any] = {
        "user": {
            "id": actor.user_id,
            "email": actor.email,
            "name": actor.name,
            "pictureUrl": actor.picture_url,
        },
        "orgs": orgs,
    }
    if grant is not None:
        answer["token"] = {
            "id": grant.id,
            "name": grant.name,
            "scopes": sorted(grant.scopes),
            "expiresAt": grant.expires_at,
        }
    return answer
