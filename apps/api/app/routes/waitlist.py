"""
POST /api/v1/waitlist: the landing page's sign-up form (docs/deploy.md, "Waitlist").

Public, with no credential, and called from a browser on showbugai.com or an environment's own web host, so
this route has a CORS policy of its own: the origins in WAITLIST_ALLOWED_ORIGINS, on the preflight and on
every answer, and no other route shares it. What a visitor can send is bounded: a 4 KiB body, the field
lengths below, five sign-ups a minute from one address, and a hidden field a person never fills in.

The address and the company are personal data. Nothing here logs them, and no answer or log line quotes what
was sent: a failure is reported by its kind alone.

The document is the one the landing page's own route wrote before this existed (collection `waitlist`, same
field names), so what is already stored stays valid. It is only ever added (app/db/waitlist.py): a repeat
address answers success and changes nothing.
"""

import hmac
import logging
import re
from datetime import datetime
from functools import cache
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from ..config import Settings
from ..db import Unavailable
from ..http import parse_json
from ..state import ServicesDep
from ..tenancy.errors import DomainError, Invalid, RateLimited
from ..tenancy.origins import normalize_origin

PATH: Final = "/api/v1/waitlist"
MAX_BODY_BYTES: Final = 4096
UNAVAILABLE_RETRY_SECONDS: Final = 5

log = logging.getLogger("app.waitlist")
router = APIRouter()

# --- what a sign-up may say -------------------------------------------------------------------------

_ONE_LINE: Final = r"^[^\x00-\x1f\x7f]*$"
_MULTI_LINE: Final = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*$"
_EMAIL: Final = re.compile(
    r"(?:[A-Za-z0-9_'+\-]+\.)*[A-Za-z0-9_'+\-]*[A-Za-z0-9_+-]@(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z]{2,}"
)


def _check_email(value: str) -> str:
    if not _EMAIL.fullmatch(value):
        raise ValueError("not an email address")
    return value


class _Model(BaseModel):
    # A number is a number and a string a string. Keys nobody asked for are dropped, not refused.
    model_config = ConfigDict(strict=True)


class _Dimensions(_Model):
    w: int = Field(ge=1, le=20_000)
    h: int = Field(ge=1, le=20_000)


def _utm(value: dict[str, Any]) -> dict[str, str]:
    """The campaign keys the visitor's page carried: each absent or a string of at most 100 characters."""
    kept: dict[str, str] = {}
    for key in ("source", "medium", "campaign", "term", "content"):
        if key in value:
            if not isinstance(value[key], str) or len(value[key]) > 100:
                raise ValueError("not a utm value")
            kept[key] = value[key]
    return kept


class _Client(_Model):
    """What the visitor's own browser disclosed. Every key is required; most may be null."""

    referrer: str | None = Field(max_length=300)
    landingPath: str | None = Field(max_length=200)
    utm: Annotated[dict[str, Any], AfterValidator(_utm)] = Field(default_factory=dict)
    timezone: str | None = Field(max_length=64)
    language: str | None = Field(max_length=35)
    screen: _Dimensions | None
    viewport: _Dimensions | None
    dpr: Annotated[int | float, Field(gt=0, le=10)] | None
    timeToSubmitMs: int | None = Field(ge=0, le=86_400_000)


def _no_telemetry() -> _Client:
    return _Client(
        referrer=None,
        landingPath=None,
        timezone=None,
        language=None,
        screen=None,
        viewport=None,
        dpr=None,
        timeToSubmitMs=None,
    )


class _Form(_Model):
    """Email is the only field a visitor must give; `website` is the honeypot."""

    email: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=254),
        AfterValidator(lambda value: _check_email(value.lower())),
    ]
    company: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=120, pattern=_ONE_LINE)
    ] = ""
    role: Literal["founder", "support", "engineering", "product", "other", ""] = ""
    workflow: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=600, pattern=_MULTI_LINE)
    ] = ""
    source: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=64, pattern=_ONE_LINE)
    ] = "landing-waitlist"
    website: str = Field(default="", max_length=256)
    client: _Client = Field(default_factory=_no_telemetry)


# --- what the request itself tells us ---------------------------------------------------------------

_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")


def _text(value: str | None, limit: int) -> str | None:
    if not value:
        return None
    return _CONTROL.sub("", value).strip()[:limit] or None


def _browser(ua: str) -> str:
    for pattern, name in (
        (r"Edg/", "Edge"),
        (r"OPR/|Opera", "Opera"),
        (r"Firefox/", "Firefox"),
        (r"Chrome/|CriOS/", "Chrome"),
        (r"Safari/", "Safari"),
    ):
        if re.search(pattern, ua):
            return name
    return "Other"


def _os(ua: str) -> str:
    for pattern, name in (
        (r"iPhone|iPad|iPod", "iOS"),
        (r"Android", "Android"),
        (r"Windows", "Windows"),
        (r"Mac OS X|Macintosh", "macOS"),
        (r"Linux|X11", "Linux"),
    ):
        if re.search(pattern, ua):
            return name
    return "Other"


def _device(ua: str) -> str:
    if re.search(r"bot|crawler|spider|headless", ua, re.IGNORECASE):
        return "bot"
    if re.search(r"iPad|Tablet", ua):
        return "tablet"
    if re.search(r"Mobi|iPhone|Android", ua):
        return "mobile"
    return "desktop" if ua else "unknown"


def _request_info(request: Request, ip_hash: str | None) -> dict[str, Any]:
    """Browser, device and language from the headers. Coarse location is not known: no CDN sits in front."""
    ua = _text(request.headers.get("user-agent"), 400) or ""
    return {
        "userAgent": ua,
        "browser": _browser(ua),
        "os": _os(ua),
        "device": _device(ua),
        "acceptLanguage": _text(request.headers.get("accept-language"), 100),
        "country": None,
        "region": None,
        "city": None,
        "ipHash": ip_hash,
    }


def hash_ip(ip: str, salt: str) -> str:
    """A salted HMAC supports the rate limit without keeping the raw address."""
    return hmac.new(salt.encode(), ip.encode(), "sha256").hexdigest()[:32]


def _document(form: _Form, request: Request, ip_hash: str | None, now: datetime) -> dict[str, Any]:
    document: dict[str, Any] = {
        "email": form.email,
        "emailDomain": form.email.partition("@")[2],
        "client": form.client.model_dump(),
        "request": _request_info(request, ip_hash),
        "source": form.source,
        "ipHash": ip_hash,
        "createdAt": now,
        "lastSeenAt": now,
        "submitCount": 1,
    }
    # Only what was given: an email-only sign-up has no company, role or workflow, as before.
    for name in ("company", "role", "workflow"):
        if value := getattr(form, name):
            document[name] = value
    return document


# --- CORS: this route's own ---------------------------------------------------------------------------


@cache
def _allowed(entries: tuple[str, ...]) -> frozenset[str]:
    return frozenset(origin for origin in map(normalize_origin, entries) if origin)


def _cors(request: Request, settings: Settings) -> dict[str, str]:
    """What lets the caller's browser read the answer: only for an origin on the list, never a wildcard."""
    origin = normalize_origin(request.headers.get("origin"))
    if origin is not None and origin in _allowed(settings.waitlist_allowed_origins):
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    return {"Vary": "Origin"}


@router.options(PATH, include_in_schema=False)
async def preflight(request: Request, services: ServicesDep) -> Response:
    headers = _cors(request, services.settings)
    if "Access-Control-Allow-Origin" in headers:
        headers |= {
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "600",
        }
    return Response(status_code=204, headers=headers)


# --- the sign-up --------------------------------------------------------------------------------------


async def _body(request: Request, cors: dict[str, str]) -> bytes:
    """The body, read only as far as the cap: a declared or a streamed excess is refused alike."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise DomainError("too_large", status=413, headers=cors)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BODY_BYTES:
            raise DomainError("too_large", status=413, headers=cors)
    return bytes(raw)


def _ok(cors: dict[str, str]) -> JSONResponse:
    return JSONResponse({"ok": True}, headers={**cors, "Cache-Control": "no-store"})


@router.post(PATH, include_in_schema=False)
async def join(request: Request, services: ServicesDep) -> JSONResponse:
    settings = services.settings
    cors = _cors(request, settings)
    if not settings.waitlist_db or not settings.waitlist_ip_salt:
        log.error("waitlist is not configured: WAITLIST_DB and WAITLIST_IP_SALT must be set")
        raise DomainError(
            "unavailable",
            status=503,
            headers={**cors, "Retry-After": str(UNAVAILABLE_RETRY_SECONDS)},
        )
    if not request.headers.get("content-type", "").lower().startswith("application/json"):
        raise DomainError("unsupported_media_type", status=415, headers=cors)
    raw = await _body(request, cors)
    try:
        form = _Form.model_validate(parse_json(raw))
    except (ValueError, ValidationError):
        # Never chained: the error would quote the address that was sent.
        raise Invalid(headers=cors) from None
    if form.website.strip():
        return _ok(cors)  # the honeypot: look successful and store nothing

    ip = request.client.host if request.client else None
    ip_hash = hash_ip(ip, settings.waitlist_ip_salt) if ip else None
    if ip_hash is not None:
        decision = services.waitlist_limiter.hit(ip_hash)
        if not decision.allowed:
            raise RateLimited(retry_after=decision.retry_after, headers=cors)

    document = _document(form, request, ip_hash, services.clock.now())
    try:
        await services.mongo.waitlist(settings.waitlist_db).add(document)
    except Unavailable as exc:
        log.error("waitlist storage unavailable: %s", exc)  # class and code only, by construction
        raise DomainError(
            "unavailable",
            status=503,
            headers={**cors, "Retry-After": str(UNAVAILABLE_RETRY_SECONDS)},
        ) from None
    return _ok(cors)
