import asyncio
import json
import math
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request, Response

from ..cpu import off_loop
from ..http import (
    ApiError,
    as_int,
    authenticate_sdk,
    cors_headers,
    jsend,
    parse_json,
    read_body,
    read_json,
)
from ..insights import facets, fingerprint
from ..integrations import summary
from ..privacy import redact_then_cut
from ..projects import Project
from ..ratelimit import address_key, hash_ip
from ..realtime import AGENT_INSTRUCTIONS
from ..sessions import Session, new_session_id
from ..storage import storage_for
from ..tenancy import demo, usage
from ..tenancy.deletion import UPLOAD_URL_SECONDS
from ..tenancy.limits import (
    DEMO_SESSIONS_PER_IP_DAY,
    MEDIA_CHUNK_MAX_BYTES,
    SESSION_MAX_EVENT_BYTES,
    SESSION_MAX_EVENT_SEGMENTS,
    SESSION_MAX_MEDIA_BYTES,
    SESSION_MAX_MEDIA_URLS,
)
from ..tenancy.media import media_extension
from ..tenancy.recordings import LocalSessions, Recordings, recordings_for
from ..tenancy.scope import ProjectScope
from ..urls import mask_url

router = APIRouter(prefix="/api/v1/sessions")

# Grace after the session cap so the final chunks still upload.
GRACE = timedelta(seconds=60)
# A page that slept through its deadline may still hand in its transcript this much later.
END_GRACE = timedelta(hours=1)
MAX_EVENTS_BODY_BYTES = 1_000_000
# The whole report: the widget's own caps (context.ts) in a 3-byte script pass 256 KB. Every field is cut below.
MAX_END_BODY_BYTES = 1_000_000
MAX_SEQ = 100_000
MAX_SDP_BYTES = 64_000
DAY = timedelta(days=1)
# A realtime call is hung up this long after the session's deadline, so an honest page ends it first.
HANGUP_GRACE = 15.0
# In development every caller is this machine, and a per-address limit would only get in the way.
LOOPBACK = frozenset({"127.0.0.1", "::1"})


_quota_locks: dict[str, asyncio.Lock] = {}


def _quota_lock(project_id: str) -> asyncio.Lock:
    return _quota_locks.setdefault(project_id, asyncio.Lock())


async def _count(state: Any, project: Project, kind: str, session_id: str, **kw: Any) -> None:
    """A usage event for an organisation's session (app/tenancy/usage.py); the built-in dev project has none."""
    services = getattr(state, "services", None)
    if project.org_id and services is not None:
        await usage.record_quietly(
            services.mongo,
            ProjectScope(project.org_id, project.id),
            kind,
            session_id,
            at=services.clock.now(),
            demo=project.public_demo,
            **kw,
        )


def _clip(value: object, n: int) -> list:
    return value[-n:] if isinstance(value, list) else []


def clean_usage(value: object, depth: int = 0) -> dict | None:
    """Keeps only finite numbers in a small nested object; the client is untrusted."""
    if not isinstance(value, dict) or depth > 3:
        return None
    out: dict = {}
    for k, v in list(value.items())[:30]:
        key = str(k).replace("\x00", "")[:40]  # BSON keys cannot hold a NUL byte
        if not key:
            continue
        if _storable_number(v):
            out[key] = v
        elif (child := clean_usage(v, depth + 1)) is not None:
            out[key] = child
    return out


def _clean_user(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    return {
        k: str(value[k])[:200]
        for k in ("userId", "accountId", "plan")
        if isinstance(value.get(k), (str, int))
    }


async def _owned_session(
    store: Recordings, session_id: str, project_id: str, origin: str
) -> Session:
    session = await store.get(session_id)
    if session is None or session.project_id != project_id:
        raise ApiError(404, "not_found", origin)
    return session


def _expired(session: Session, project: Project, grace: timedelta) -> bool:
    started = datetime.fromisoformat(session.started_at)
    return datetime.now(UTC) > started + timedelta(seconds=project.max_session_seconds) + grace


async def _recording_session(
    store: Recordings, session_id: str, project: Project, origin: str
) -> Session:
    """A session that may still receive chunks: its own project's, not ended, inside its deadline."""
    session = await _owned_session(store, session_id, project.id, origin)
    if session.status != "active":
        raise ApiError(409, "session_ended", origin)
    if _expired(session, project, GRACE):
        raise ApiError(410, "session_expired", origin)
    return session


def _address(request: Request) -> str | None:
    """The hash a client address is limited under, or None for this machine in development (it is every caller)."""
    settings = request.app.state.settings
    host = request.client.host if request.client else ""
    if not settings.is_production and host in LOOPBACK:
        return None
    salt = f"sessions:{settings.ip_hash_salt or settings.dev_storage_secret}"
    return hash_ip(address_key(host), salt)


async def _admit(
    request: Request, store: Recordings, project: Project, origin: str, subject: str | None
) -> None:
    """
    Refuses a session start that would break a limit: the project's own, then the organisation's and the
    platform's daily ceilings (the spend ceiling: it fails closed, with no way to raise it from a page), and
    last, one of this client address's slots. The counts are read before the slot is taken, so a refusal
    never uses one up. The ceilings are read, not claimed: a few starts racing for the last place may
    overshoot by about as many.

    The public demo has a daily ceiling of its own in place of the platform's (its sessions are not counted there,
    so it can never refuse a customer), and a daily limit per address on top of the hourly one.
    """
    settings = request.app.state.settings
    if await store.recent_count(timedelta(hours=1)) >= project.max_sessions_per_hour:
        raise ApiError(429, "rate_limited", origin)
    monthly = project.max_sessions_per_month
    if monthly is not None and await store.recent_count(timedelta(days=30)) >= monthly:
        raise ApiError(429, "rate_limited", origin)
    if project.public_demo:
        if await store.recent_count(DAY) >= settings.demo_daily_sessions:
            raise ApiError(503, "demo_busy", origin)
    elif await store.org_count(DAY) >= settings.org_daily_sessions:
        raise ApiError(429, "org_daily_limit", origin)
    elif await store.platform_count(DAY) >= settings.platform_daily_sessions:
        raise ApiError(503, "capacity", origin)
    if subject is None:
        return
    if project.public_demo and await store.address_count(subject, DAY) >= DEMO_SESSIONS_PER_IP_DAY:
        raise ApiError(429, "ip_limited", origin)
    if not await store.claim_address(subject, project.max_sessions_per_ip_hour):
        raise ApiError(429, "ip_limited", origin)


@router.post("")
async def create_session(request: Request):
    auth = await authenticate_sdk(request)
    project, origin = auth.project, auth.origin
    state = request.app.state

    body = await read_json(request)
    session_id = new_session_id()
    store = recordings_for(state, project)
    subject = _address(request)
    extra: dict | None = None
    view_token: str | None = None
    if project.public_demo:
        host = request.client.host if request.client else ""
        if not await demo.check_challenge(
            state.ticket_http, state.settings.turnstile_secret, body.get("challenge"), host
        ):
            raise ApiError(403, "challenge_failed", origin)
        view_token, view_hash = demo.new_view_token()
        # Out of the platform's count, the address's hash for its daily limit, the hash of the visitor's token.
        extra = {"demo": True, "ip_hash": subject or "local", "view_token_hash": view_hash}

    # Reserve the quota slot (a row) before the slow provider call, under a lock, so concurrent
    # creates can't all pass the check. A provider failure releases the slot.
    async with _quota_lock(project.id):
        await _admit(request, store, project, origin, subject)
        # Everything an organisation stores sits under its id, so one prefix is one tenant.
        url = mask_url(body.get("url"))
        user_agent = request.headers.get("user-agent", "")[:512]
        await store.create(
            id=session_id,
            url=url,
            user_agent=user_agent,
            end_user=_clean_user(body.get("user")),
            realtime_provider=state.realtime.name,
            env=facets.session_env(user_agent, url, body.get("env")),
            extra=extra,
        )

    try:
        client = await state.realtime.create_client_session(
            instructions=AGENT_INSTRUCTIONS, session_id=session_id
        )
    except Exception:
        request.app.state.log.exception("realtime provider failed")
        await store.delete(session_id)
        raise ApiError(502, "realtime_unavailable", origin) from None
    await _count(state, project, "session.started", session_id)
    sdk_keys = getattr(state, "sdk_keys", None)
    if project.org_id and sdk_keys is not None:
        await sdk_keys.touch(project.public_key, datetime.now(UTC))
    created = {
        "sessionId": session_id,
        "maxSessionSeconds": project.max_session_seconds,
        "realtime": client.to_api(),
    }
    if view_token is not None:
        created["viewToken"] = view_token  # the visitor's key to their own report (routes/demo.py)
    return jsend(created, 201, origin)


@router.post("/{session_id}/realtime")
async def realtime_call(session_id: str, request: Request):
    """
    The relay: the browser's WebRTC offer in, the provider's answer out. The call is opened from here, so the
    browser never holds a provider credential, a session gets one call, and the call id is ours to hang up
    at the session's deadline (realtime/calls.py), whatever a tampered page does.
    """
    auth = await authenticate_sdk(request)
    project, origin = auth.project, auth.origin
    state = request.app.state
    store = recordings_for(state, project)
    session = await _recording_session(store, session_id, project, origin)

    offer = (await read_body(request, MAX_SDP_BYTES)).decode("utf-8", errors="replace")
    if not offer.startswith("v=0"):
        raise ApiError(400, "bad_request", origin)
    # One call per session, and a failed one is not retried: a second offer is how more calls get opened.
    if not await store.count_up(session_id, "realtime_calls", 1):
        raise ApiError(409, "already_connected", origin)
    try:
        call = await state.realtime.connect(instructions=AGENT_INSTRUCTIONS, offer_sdp=offer)
    except Exception:
        state.log.exception("realtime provider failed")
        raise ApiError(502, "realtime_unavailable", origin) from None
    if call.call_id is None:
        # A call that cannot be hung up is not handed over: the cap is a guarantee, not a best effort. The
        # provider's side never completes without our answer, so nothing is spent.
        state.log.error("the realtime provider gave no call id, so the call is refused")
        raise ApiError(502, "realtime_unavailable", origin)
    deadline = datetime.fromisoformat(session.started_at) + timedelta(
        seconds=project.max_session_seconds
    )
    left = (deadline - datetime.now(UTC)).total_seconds()
    await _count(state, project, "voice.connected", session_id)
    connected_at = datetime.now(UTC)
    ceiling = project.max_session_seconds + HANGUP_GRACE

    async def count_seconds() -> None:
        """At the hang-up, by `/end` or at the deadline (an abandoned page's call too): the seconds it was open."""
        seconds = usage.voice_seconds(connected_at, datetime.now(UTC), ceiling)
        await _count(state, project, "voice.seconds", session_id, quantity=seconds)

    state.reaper.watch(session_id, call.call_id, left + HANGUP_GRACE, count_seconds)
    # The session may have ended while the call was being set up: /end then found no call to hang up.
    now = await store.get(session_id)
    if now is None or now.status != "active":
        state.reaper.hang_up(session_id)
    return Response(
        call.sdp, status_code=201, media_type="application/sdp", headers=cors_headers(origin)
    )


@router.post("/{session_id}/upload-url")
async def upload_url(session_id: str, request: Request):
    auth = await authenticate_sdk(request)
    project, origin = auth.project, auth.origin
    store = recordings_for(request.app.state, project)
    session = await _recording_session(store, session_id, project, origin)

    body = await read_json(request)
    seq = as_int(body.get("seq"))
    if seq is None or not 0 <= seq <= MAX_SEQ:
        raise ApiError(400, "bad_seq", origin)
    # The chunk's size is signed into the URL, so S3 stores exactly this many bytes and no more.
    size = as_int(body.get("size"))
    if size is None or not 1 <= size <= MEDIA_CHUNK_MAX_BYTES:
        raise ApiError(400, "bad_size", origin)

    # Never sign a client-chosen type (a text/html object would be stored XSS on the bucket origin).
    ext = media_extension(body.get("contentType")) or "webm"
    content_type = f"video/{ext}"
    if not await store.count_up(session_id, "media_urls", SESSION_MAX_MEDIA_URLS):
        raise ApiError(429, "session_quota", origin)
    if not await store.count_up(session_id, "media_bytes", SESSION_MAX_MEDIA_BYTES, by=size):
        raise ApiError(429, "session_quota", origin)
    # One object per MediaRecorder chunk (avoids S3's 5 MB multipart minimum; the worker stitches them).
    key = f"{session.prefix}/media/{seq:06d}.{ext}"
    state = request.app.state
    storage = storage_for(state.local_storage, project.id, settings=state.settings)
    url = await storage.presign_put(
        key, content_type=content_type, content_length=size, expires_in_sec=UPLOAD_URL_SECONDS
    )
    return jsend({"url": url, "key": key}, 200, origin)


def _segment(raw: bytes) -> tuple[int | None, bytes | None]:
    """
    The body's seq and its rrweb events as one NDJSON segment, one JSON object a line: the dashboard streams
    them back without parsing, so only objects are kept. Raises ValueError for a body that is not JSON.
    """
    parsed = parse_json(raw)
    if not isinstance(parsed, dict) or not isinstance(events := parsed.get("events"), list):
        return None, None
    try:  # ASCII-escaped: lone surrogates are safe
        lines = [json.dumps(e, separators=(",", ":")) for e in events if isinstance(e, dict)]
    except RecursionError:
        raise ValueError("too deeply nested") from None
    return as_int(parsed.get("seq")), "\n".join(lines).encode()


@router.post("/{session_id}/events")
async def ingest_events(session_id: str, request: Request):
    auth = await authenticate_sdk(request)
    project, origin = auth.project, auth.origin
    store = recordings_for(request.app.state, project)
    session = await _recording_session(store, session_id, project, origin)

    raw = await read_body(request, MAX_EVENTS_BODY_BYTES)
    try:
        seq, ndjson = await off_loop(_segment, raw)
    except ValueError:
        raise ApiError(400, "bad_json", origin) from None
    if ndjson is None or seq is None or not 0 <= seq <= MAX_SEQ:
        raise ApiError(400, "bad_request", origin)
    state = request.app.state
    if not await store.count_up(session_id, "event_segments", SESSION_MAX_EVENT_SEGMENTS):
        raise ApiError(429, "session_quota", origin)
    if not await store.count_up(session_id, "event_bytes", SESSION_MAX_EVENT_BYTES, by=len(ndjson)):
        raise ApiError(429, "session_quota", origin)
    key = f"{session.prefix}/events/{seq:06d}.ndjson"
    storage = storage_for(state.local_storage, project.id, settings=state.settings)
    await storage.put_object(key, ndjson, "application/x-ndjson")
    return jsend({"ok": True}, 200, origin)


@router.post("/{session_id}/end")
async def end_session(session_id: str, request: Request):
    auth = await authenticate_sdk(request)
    project, origin = auth.project, auth.origin
    store = recordings_for(request.app.state, project)
    session = await _owned_session(store, session_id, project.id, origin)
    request.app.state.reaper.hang_up(session_id)  # the session is over, so is its call
    local = isinstance(store, LocalSessions)
    worker = request.app.state.worker if local else request.app.state.services.worker
    if session.status != "active":
        # A repeated /end changes nothing; for the dev project it gives a failed ticket another try.
        if local:
            worker.enqueue(session_id)
        return jsend({"ok": True}, 200, origin)
    if _expired(session, project, END_GRACE):
        raise ApiError(410, "session_expired", origin)

    body = await read_json(request, MAX_END_BODY_BYTES)
    transcript = [
        {
            "role": "agent" if t.get("role") == "agent" else "user",
            "text": redact_then_cut(str(t.get("text") or ""), 4000),
            "at": _number(t.get("at")),
        }
        for t in _clip(body.get("transcript"), 200)
        if isinstance(t, dict)
    ]
    raw_ctx = body.get("context")
    console_logs = (
        _clean_console_entries(raw_ctx.get("consoleLogs"), 100) if isinstance(raw_ctx, dict) else []
    )
    network_requests = (
        _clean_network_entries(raw_ctx.get("networkRequests"), 100)
        if isinstance(raw_ctx, dict)
        else []
    )
    context = (
        {
            "consoleLogs": console_logs,
            "networkRequests": network_requests,
            "consoleErrors": _clean_console_entries(raw_ctx.get("consoleErrors"), 50)
            or [entry for entry in console_logs if entry["level"] not in {"debug", "log", "info"}][
                -50:
            ],
            "failedRequests": _clean_network_entries(raw_ctx.get("failedRequests"), 50)
            or [
                entry
                for entry in network_requests
                if entry["status"] == 0 or entry["status"] >= 400
            ][-50:],
            "clicks": _clean_clicks(raw_ctx.get("clicks")),
            "navigations": _clean_navigations(raw_ctx.get("navigations")),
        }
        if isinstance(raw_ctx, dict)
        else None
    )

    host, _ = fingerprint.split_url(session.url)
    await store.end(
        session_id,
        transcript=transcript,
        context=context,
        usage=clean_usage(body.get("usage")),
        sig=fingerprint.signature(context, host),
    )
    # The deliveries were queued with the session's end (the outbox); this only saves a poll.
    if local:
        worker.enqueue(session_id)  # never raises; ticket failures don't affect this response
    else:
        worker.wake()
        # Whatever the project is connected to, the report gets a title and a summary.
        if project.org_id:
            summary.start(request.app.state, ProjectScope(project.org_id, project.id), session_id)
    return jsend({"ok": True}, 200, origin)


def _clean_console_entries(value: object, limit: int) -> list[dict]:
    """Re-shape bounded browser console entries; captured text is untrusted."""
    out = []
    for entry in _clip(value, limit):
        if isinstance(entry, dict):
            out.append(
                {
                    "level": str(entry.get("level") or "log")[:20],
                    "message": redact_then_cut(str(entry.get("message") or ""), 1000),
                    "at": _number(entry.get("at")),
                }
            )
    return out


def _clean_clicks(value: object) -> list[dict]:
    return [
        {
            "selector": str(c.get("selector") or "")[:200],
            "text": redact_then_cut(str(c.get("text") or ""), 100),
            "at": _number(c.get("at")),
        }
        for c in _clip(value, 10)
        if isinstance(c, dict)
    ]


def _clean_network_entries(value: object, limit: int) -> list[dict]:
    """Keep diagnostic request metadata only—never headers, query strings or bodies."""
    out = []
    for entry in _clip(value, limit):
        if not isinstance(entry, dict):
            continue
        status = as_int(entry.get("status"))
        duration = _number(entry.get("durationMs"))
        # Defence in depth if a modified SDK submits a raw URL: masked like a page URL (no query, no
        # credentials, no card numbers). Fragments never reach an HTTP server, so none is kept either.
        url = mask_url(str(entry.get("url") or "").split("#", 1)[0], 300)
        out.append(
            {
                "type": "xhr" if entry.get("type") == "xhr" else "fetch",
                "method": str(entry.get("method") or "GET").upper()[:10],
                "url": url,
                "status": status if status is not None and 0 <= status <= 999 else 0,
                "durationMs": max(0, min(duration, 3_600_000)),
                "at": _number(entry.get("at")),
            }
        )
    return out


def _clean_navigations(value: object) -> list[dict]:
    """
    SPA route changes from the SDK (already URL-masked and card-redacted client-side); the client is untrusted,
    so re-shape, mask, redact and clip.
    """
    out = []
    for n in _clip(value, 30):
        if isinstance(n, dict):
            out.append(
                {
                    "url": mask_url(n.get("url")),
                    "from": mask_url(n.get("from")),
                    "title": redact_then_cut(str(n.get("title") or ""), 300),
                    "at": _number(n.get("at")),
                }
            )
    return out


# JSON has no integer limit; MongoDB stores at most 64 bits, and a bigger int fails the whole write.
_INT64_LIMIT = 2**63


def _storable_number(value: object) -> bool:
    """A finite float, or an int that fits in 64 bits (`math.isfinite` itself overflows past ~1e308)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return -_INT64_LIMIT <= value < _INT64_LIMIT
    return isinstance(value, float) and math.isfinite(value)


def _number(value: object) -> float | int:
    return value if _storable_number(value) else 0  # type: ignore[return-value]
