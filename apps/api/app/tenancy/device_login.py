"""
The browser sign-in for machines: how a CLI gets an API token without a person copying a secret out of the
dashboard (OAuth's device authorisation grant, RFC 8628, answering in this API's own error shape).

  start     a terminal asks for a code. It is given a long `device_code`, which only it knows, and a short
            `user_code` to show a person, and it then polls.
  describe  the approval page, for a signed-in person, shows what is being asked and where they may approve it.
  approve   the person picks an organisation they own or administer. An ordinary API token is made for it, as that
            person, with the scopes the terminal asked for (read-only unless it said more), in the same transaction
            that marks the request approved. The secret waits in the row, sealed (`SecretBox`), until it is collected.
  deny      the person refuses.
  poll      the terminal collects the token, once: the row then holds no secret and answers like an unknown code.

The device code is 256 random bits and only its SHA-256 is stored (the row's `_id`). The short code is typed by
people, so it is only 20^8 possibilities: it is matched by hash, lives ten minutes, and approving needs a signed-in
owner or admin who is shown which tool is asking. As with every device flow, the page can only say what it knows:
approving a code someone else read out to you gives that person a token for your organisation, so the page names
the tool, the scopes and who the token will act as.
"""

import re
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import DuplicateKey, Tx
from ..ratelimit import RateLimiter, address_key
from ..state import Services
from . import accounts, api_tokens, scopes, tokens
from .dashboard_auth import Actor, org_access, rank
from .errors import Conflict, DomainError, Invalid, NotFound, RateLimited
from .ids import is_id

CODE_LIFETIME: Final = timedelta(minutes=10)
POLL_INTERVAL: Final = 5  # seconds a terminal leaves between polls
SLOW_DOWN_STEP: Final = (
    5  # added to the interval each time a terminal polls too fast (RFC 8628, 3.5)
)
MAX_INTERVAL: Final = 60
# A poll this many seconds early is network jitter, not a terminal that ignores `interval`.
EARLY_SLACK: Final = 1.0
# No vowels, so a code never spells a word, and nothing that reads as another character: RFC 8628's own advice.
USER_CODE_ALPHABET: Final = "BCDFGHJKLMNPQRSTVWXZ"
USER_CODE_LENGTH: Final = 8
MAX_CLIENT_NAME: Final = 60
DEFAULT_CLIENT: Final = "Showbug CLI"
_ATTEMPTS: Final = 5  # new short codes tried when one is already taken

_DEVICE_CODE: Final = re.compile(r"^[A-Za-z0-9_-]{43}$")
_USER_CODE: Final = re.compile(rf"^[{USER_CODE_ALPHABET}]{{{USER_CODE_LENGTH}}}$")


def default_scopes() -> list[str]:
    """What a terminal gets when it asks for nothing in particular: every read, no write (sorted, like any scopes)."""
    return sorted(name for name in scopes.SCOPES if name.endswith(":read"))


def clean_client_name(value: object) -> str | None:
    """
    The name a terminal gives itself, as one short plain line: it is shown to the person who approves, so spaces
    are collapsed and anything that does not print (controls, zero-width and direction marks) is dropped.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise Invalid("invalid_client_name", field="clientName")
    line = "".join(ch for ch in " ".join(value.split()) if ch.isprintable())
    return line[:MAX_CLIENT_NAME].strip() or None


def normalize_user_code(value: object) -> str | None:
    """The short code as it is matched (`bcdf-ghjk` is `BCDFGHJK`), or None when it cannot be one."""
    if not isinstance(value, str) or len(value) > 32:
        return None
    code = re.sub(r"[\s-]", "", value).upper()
    return code if _USER_CODE.fullmatch(code) else None


def display(code: str) -> str:
    """`BCDFGHJK` as a person reads and types it: `BCDF-GHJK`."""
    return f"{code[:4]}-{code[4:]}"


def _context(device_id: str) -> str:
    return f"device_code:{device_id}"  # binds a sealed token to its own row


def _limit(limiter: RateLimiter, key: str) -> None:
    decision = limiter.hit(key)
    if not decision.allowed:
        raise RateLimited(retry_after=decision.retry_after, headers=decision.headers())


# --- the terminal's side ----------------------------------------------------------------------------


async def start(services: Services, body: Mapping[str, Any], address: str) -> dict[str, Any]:
    """A terminal asks to sign in. `address` is the caller's, which the rate limit is kept per."""
    _limit(services.device_start_limiter, f"a:{address_key(address)}")
    client = clean_client_name(body.get("clientName"))
    asked = body.get("scopes")
    granted = default_scopes() if asked is None else scopes.check_scopes(asked)
    days = api_tokens.expiry_days(body.get("expiresInDays"))
    now = services.clock.now()
    device_code = secrets.token_urlsafe(32)
    codes = services.mongo.identity().coll("device_codes")
    for _ in range(_ATTEMPTS):
        user_code = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))
        row: dict[str, Any] = {
            "_id": tokens.hash_token(device_code),
            "user_code_hash": tokens.hash_token(user_code),
            "status": "pending",
            "scopes": granted,
            "expires_in_days": days,
            "interval": POLL_INTERVAL,
            "created_at": now,
            "expires_at": now + CODE_LIFETIME,
        }
        if client:
            row["client_name"] = client
        try:
            await codes.insert_one(row)
        except DuplicateKey:
            continue  # that short code is taken right now: draw another
        site = services.settings.dashboard_base_url
        return {
            "deviceCode": device_code,
            "userCode": display(user_code),
            "verificationUri": f"{site}/device",
            "verificationUriComplete": f"{site}/device?code={display(user_code)}",
            "expiresIn": int(CODE_LIFETIME.total_seconds()),
            "interval": POLL_INTERVAL,
            "scopes": granted,
            "clientName": client,
        }
    raise DomainError("busy", status=503)


async def poll(services: Services, body: Mapping[str, Any], address: str) -> dict[str, Any]:
    """
    The terminal asks whether it has been approved. Every answer but success is an error whose code says what to do:
    `authorization_pending` (keep polling), `slow_down` (poll less often), `access_denied`, `expired_token` and
    `invalid_device_code` (stop). Success is answered once.
    """
    _limit(services.device_poll_limiter, f"a:{address_key(address)}")
    code = body.get("deviceCode")
    if not isinstance(code, str) or not _DEVICE_CODE.fullmatch(code):
        raise DomainError("invalid_device_code", status=400)
    codes = services.mongo.identity().coll("device_codes")
    row = await codes.find_one({"_id": tokens.hash_token(code)}, reveal=["token_enc"])
    if row is None:
        raise DomainError("invalid_device_code", status=400)
    now = services.clock.now()
    if row["expires_at"] <= now:
        raise DomainError("expired_token", status=400)
    match row["status"]:
        case "approved":
            return await _collect(services, row, now)
        case "denied":
            raise DomainError("access_denied", status=400)
        case "pending":
            await _still_waiting(services, row, now)
    raise DomainError("invalid_device_code", status=400)  # already collected


async def _still_waiting(services: Services, row: Mapping[str, Any], now: datetime) -> None:
    """Notes the poll, and tells a terminal that came back sooner than it was told to to slow down."""
    last = row.get("last_polled_at")
    interval = row["interval"]
    early = last is not None and (now - last).total_seconds() < interval - EARLY_SLACK
    change: dict[str, Any] = {"last_polled_at": now}
    if early:
        interval = min(interval + SLOW_DOWN_STEP, MAX_INTERVAL)
        change["interval"] = interval
    await (
        services.mongo.identity()
        .coll("device_codes")
        .update_one({"_id": row["_id"], "status": "pending"}, {"$set": change})
    )
    if early:
        raise DomainError("slow_down", status=400, headers={"Retry-After": str(interval)})
    raise DomainError("authorization_pending", status=400)


async def _collect(services: Services, row: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """Hands over the token and forgets it. The claim is the update: only one of two simultaneous polls wins it."""
    sealed = row.get("token_enc")
    if not sealed:
        raise DomainError("invalid_device_code", status=400)
    secret = services.secrets.open(sealed, context=_context(row["_id"]))
    claimed = await (
        services.mongo.identity()
        .coll("device_codes")
        .update_one(
            {"_id": row["_id"], "status": "approved"},
            {"$set": {"status": "consumed", "consumed_at": now}, "$unset": {"token_enc": ""}},
        )
    )
    if not claimed.matched:
        raise DomainError("invalid_device_code", status=400)
    return {
        "token": secret,
        "tokenType": "Bearer",
        "orgId": row["granted_org"],
        "scopes": list(row["scopes"]),
        "expiresAt": row["token_expires_at"],
        "name": row["token_name"],
    }


# --- the approval page's side -----------------------------------------------------------------------


async def _request(
    services: Services, actor: Actor, user_code: object
) -> tuple[str, dict[str, Any]]:
    """The request a person typed or followed a link to. Unknown is the same 404 whatever was wrong with the code."""
    _limit(services.device_poll_limiter, f"u:{actor.user_id}")
    code = normalize_user_code(user_code)
    if code is None:
        raise NotFound()
    row = await (
        services.mongo.identity()
        .coll("device_codes")
        .find_one({"user_code_hash": tokens.hash_token(code)})
    )
    if row is None:
        raise NotFound()
    return code, row


def _open(row: Mapping[str, Any], now: datetime) -> None:
    """A request can be decided only while its ten minutes last and nobody has decided it."""
    if row["expires_at"] <= now:
        raise DomainError("expired_token", status=410)
    if row["status"] != "pending":
        raise Conflict("already_decided")


async def describe(services: Services, actor: Actor, user_code: object) -> dict[str, Any]:
    """What the approval page shows: who is asking, for what, and the organisations this person may approve for."""
    code, row = await _request(services, actor, user_code)
    if row["expires_at"] <= services.clock.now():
        raise DomainError("expired_token", status=410)
    me = await accounts.me(services, actor)
    return {
        "userCode": display(code),
        "clientName": row.get("client_name"),
        "scopes": [{"name": s, "description": scopes.SCOPES.get(s, "")} for s in row["scopes"]],
        "expiresInDays": row["expires_in_days"],
        "expiresAt": row["expires_at"],
        # What the terminal will have once it collects it: a collected token is still an approved request.
        "status": "approved" if row["status"] == "consumed" else row["status"],
        "orgs": [
            {"id": org["id"], "name": org["name"], "role": org["role"]}
            for org in me["orgs"]
            if org["status"] == "active" and rank(org["role"]) >= rank("admin")
        ],
    }


async def approve(
    services: Services, actor: Actor, user_code: object, org_id: object
) -> dict[str, Any]:
    """
    The token is made like any other (an owner or admin of the organisation, its limits, its audit event) and the
    request is marked approved in the same transaction, so there is never a token no request knows about nor an
    approval with no token. If the request is decided or expires meanwhile, nothing is made.
    """
    code, row = await _request(services, actor, user_code)
    if not is_id(org_id):
        raise Invalid("invalid_org", field="orgId")
    now = services.clock.now()
    _open(row, now)
    access = await org_access(services, actor, org_id, "admin", None)
    client = row.get("client_name")

    async def approved(tx: Tx, secret: str, made: Mapping[str, Any]) -> None:
        moved = await (
            tx.identity()
            .coll("device_codes")
            .update_one(
                {"_id": row["_id"], "status": "pending", "expires_at": {"$gt": now}},
                {
                    "$set": {
                        "status": "approved",
                        "user_id": actor.user_id,
                        "granted_org": org_id,
                        "token_id": made["_id"],
                        "token_name": made["name"],
                        "token_expires_at": made["expires_at"],
                        "token_enc": services.secrets.seal(secret, context=_context(row["_id"])),
                        "approved_at": now,
                    }
                },
            )
        )
        if not moved.matched:
            raise Conflict(
                "already_decided"
            )  # decided or expired since it was read: no token is made

    made = await api_tokens.create_token(
        services,
        actor,
        access,
        f"{client or DEFAULT_CLIENT} (browser login)",
        row["scopes"],
        row["expires_in_days"],
        source={"via": "device_login", **({"client": client} if client else {})},
        within=approved,
    )
    return {"status": "approved", "tokenId": made["id"], "orgId": org_id, "userCode": display(code)}


async def deny(services: Services, actor: Actor, user_code: object) -> dict[str, Any]:
    code, row = await _request(services, actor, user_code)
    now = services.clock.now()
    _open(row, now)
    moved = await (
        services.mongo.identity()
        .coll("device_codes")
        .update_one(
            {"_id": row["_id"], "status": "pending", "expires_at": {"$gt": now}},
            {"$set": {"status": "denied", "user_id": actor.user_id, "denied_at": now}},
        )
    )
    if not moved.matched:
        raise Conflict("already_decided")
    return {"status": "denied", "userCode": display(code)}
