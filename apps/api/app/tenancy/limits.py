"""
Every number that bounds what a pilot's page or a dashboard user may ask of the platform, in one module,
so the limits the routes enforce, the dashboard validates and docs/sdk-api.md publishes cannot drift
apart.

A project's own limits live in `projects.limits` and are chosen by an org admin, so they can only move
inside the platform's ceilings. One function guards each direction:

- `effective_limits` is how the data plane reads whatever the database holds. It is forgiving: a missing,
  malformed or out-of-range value becomes something safe, so a bad row can never switch a limit off.
- `check_limits_patch` is how the dashboard writes. It is strict: a bad value is refused, never repaired.

For a count, 0 means "none allowed": a way to pause new sessions without suspending the project.
"""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from datetime import timedelta
from typing import Final

from .errors import Invalid


@dataclass(frozen=True, slots=True)
class Limits:
    """One project's limits, under the names `projects.limits` stores them by."""

    max_session_seconds: int
    max_sessions_per_hour: int
    max_sessions_per_month: int
    max_sessions_per_ip_hour: int

    def to_doc(self) -> dict[str, int]:
        return asdict(self)


DEFAULT_LIMITS: Final = Limits(
    max_session_seconds=180,
    max_sessions_per_hour=30,
    max_sessions_per_month=1000,
    max_sessions_per_ip_hour=10,
)
# A session shorter than this cannot hold a conversation, whatever the validator would allow.
FLOORS: Final = Limits(
    max_session_seconds=30,
    max_sessions_per_hour=0,
    max_sessions_per_month=0,
    max_sessions_per_ip_hour=0,
)
CEILINGS: Final = Limits(
    max_session_seconds=600,
    max_sessions_per_hour=300,
    max_sessions_per_month=10_000,
    max_sessions_per_ip_hour=60,
)
LIMIT_KEYS: Final = tuple(f.name for f in fields(Limits))


def effective_limits(stored: object) -> Limits:
    """
    The limits a project runs under, from its stored `limits` value (None, junk, or a partial document
    all work). Unknown keys are ignored, a value that is not a whole number falls back to the default,
    and a whole number outside the platform's range is pulled back into it, so a count below zero closes
    the gate rather than opening it.
    """
    if not isinstance(stored, Mapping):
        return DEFAULT_LIMITS
    chosen: dict[str, int] = {}
    for name in LIMIT_KEYS:
        value = stored.get(name)
        low, high = getattr(FLOORS, name), getattr(CEILINGS, name)
        # `type(...) is int`, not isinstance: True is an int to Python and must not read as 1.
        chosen[name] = (
            max(low, min(high, value)) if type(value) is int else getattr(DEFAULT_LIMITS, name)
        )
    return Limits(**chosen)


def check_limits_patch(value: object) -> dict[str, int]:
    """
    A dashboard request to change limits, validated: a mapping of known names to whole numbers within
    the platform's range. Returns exactly what was asked for (a partial update), or raises Invalid.
    """
    if not isinstance(value, Mapping):
        raise Invalid("invalid_limits")
    patch: dict[str, int] = {}
    for name, number in value.items():
        if name not in LIMIT_KEYS or type(number) is not int:
            raise Invalid("invalid_limits")
        if not getattr(FLOORS, name) <= number <= getattr(CEILINGS, name):
            raise Invalid("invalid_limits")
        patch[name] = number
    return patch


# --- SDK protocol -----------------------------------------------------------------------------------

# A session token and its uploads stay good this long after the session's deadline, so a recording that
# ends exactly at the cap can still deliver its last chunk and its /end.
GRACE_SECONDS: Final = 60
# The highest sequence number a route accepts. TenantStorage's own MAX_SEQ (999 999) is what its keys can
# hold; this is the stricter, deliberate cap.
MAX_ROUTE_SEQ: Final = 100_000

# Request bodies are read up to these many bytes and refused with 413 beyond them, before any parsing.
MAX_SMALL_BODY_BYTES: Final = 8_192  # create, upload-url, cancel
MAX_EVENTS_BODY_BYTES: Final = 1_000_000  # one replay segment
MAX_END_BODY_BYTES: Final = 256_000  # the transcript, page context and usage
# A /end sent with no credential headers (a page-unload beacon) carries its key and token in the body, so
# the server has to read and parse that body before it knows who is calling. Browsers cap beacon and
# keepalive bodies at 64 KiB anyway; an anonymous caller gets no more than that.
MAX_BEACON_BODY_BYTES: Final = 65_536

# What one session may consume in total. The SDK sends one segment and one chunk every 5 s and retries a
# chunk's URL twice, so a 600 s session at the ceiling needs about 130 segments and 400 URLs: these leave
# room for that and stop a script holding a session token from being a free upload endpoint.
SESSION_MAX_EVENT_SEGMENTS: Final = 400
SESSION_MAX_EVENT_BYTES: Final = 20_000_000
SESSION_MAX_MEDIA_URLS: Final = 600

UPLOAD_URL_TTL_SECONDS: Final = 300

# --- Dashboard input --------------------------------------------------------------------------------

# The origins a project lists: how many, and how long each (scheme, host and port together) may be. The
# database validator on `projects.allowed_origins` says the same, and a test holds the two together.
MAX_ALLOWED_ORIGINS: Final = 50
MAX_ORIGIN_LENGTH: Final = 253

# --- Dashboard credentials --------------------------------------------------------------------------

DASHBOARD_TOKEN_TTL: Final = timedelta(days=7)
INVITE_TTL: Final = timedelta(days=7)
LOGIN_MAX_FAILURES: Final = 5
LOGIN_LOCKOUT: Final = timedelta(minutes=15)
