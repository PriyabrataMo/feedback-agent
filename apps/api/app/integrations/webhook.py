"""
Signed webhook events (payload v1).

    POST <url>
    Showbug-Event-Id:  evt_...            same on every retry of one event: dedupe on it
    Showbug-Signature: t=<unix>,v1=<hex>  hex = HMAC-SHA256(secret, f"{t}.{raw body}")
    {"id": "evt_...", "type": "session.completed" | "ticket.created" | "ping", "created_at": ISO-8601, "data": {...}}

For 24 hours after a rotation the header carries a second `v1=`, signed with the old secret, so a
receiver can switch secrets without dropping events. Receivers should reject a `t` older than 5 minutes.
"""

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Sequence
from typing import Any

import httpx

from ..tickets import TicketError
from ..tickets.base import is_retryable_status, parse_retry_after
from .ssrf import Resolver, UnsafeUrl, safe_post, system_resolver

TOLERANCE_SECONDS = 300
EVENTS = ("session.completed", "ticket.created")


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def _mac(secret: str, timestamp: int, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def signature_header(secrets_: Sequence[str], timestamp: int, body: bytes) -> str:
    return ",".join([f"t={timestamp}", *(f"v1={_mac(s, timestamp, body)}" for s in secrets_)])


def verify(
    header: str,
    secret: str,
    body: bytes,
    *,
    now: float | None = None,
    tolerance: int = TOLERANCE_SECONDS,
) -> bool:
    """What a receiver runs. Constant-time, and refuses stale timestamps (replays)."""
    parts = [p.partition("=") for p in header.split(",")]
    stamps = [v for k, _, v in parts if k == "t"]
    if len(stamps) != 1 or not stamps[0].isdigit():
        return False
    ts = int(stamps[0])
    if abs((time.time() if now is None else now) - ts) > tolerance:
        return False
    expected = _mac(secret, ts, body)
    return any(k == "v1" and hmac.compare_digest(v, expected) for k, _, v in parts)


def encode(event_id: str, event_type: str, created_at: str, data: dict[str, Any]) -> bytes:
    payload = {"id": event_id, "type": event_type, "created_at": created_at, "data": data}
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str).encode()


async def send(
    client: httpx.AsyncClient,
    url: str,
    *,
    event_id: str,
    body: bytes,
    secrets_: Sequence[str],
    production: bool,
    resolve: Resolver = system_resolver,
    clock: float | None = None,
) -> int:
    """Deliver once. Returns the status code; raises TicketError (retryable or not) on failure."""
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Showbug-Webhooks/1",
        "Showbug-Event-Id": event_id,
        "Showbug-Signature": signature_header(
            secrets_, int(time.time() if clock is None else clock), body
        ),
    }
    try:
        answer = await safe_post(
            client, url, content=body, headers=headers, production=production, resolve=resolve
        )
    except UnsafeUrl as exc:
        raise TicketError(f"webhook url refused: {exc.reason}") from None
    except (httpx.HTTPError, TimeoutError) as exc:
        raise TicketError(f"webhook request failed: {type(exc).__name__}", retryable=True) from None
    status = answer.status
    if 200 <= status < 300:
        return status
    if 300 <= status < 400:
        raise TicketError(
            f"webhook answered a redirect (HTTP {status}); redirects are not followed",
            status=status,
        )
    raise TicketError(
        f"webhook returned HTTP {status}",
        retryable=is_retryable_status(status),
        retry_after=parse_retry_after(httpx.Response(status, headers=answer.headers)),
        status=status,
    )
