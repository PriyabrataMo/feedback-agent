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


# --- The public demo ---------------------------------------------------------------------------------

# A project marked `public_demo` (docs/public-demo.md) runs under these whatever its stored limits say: anyone on
# the internet can start one of its sessions, so each visitor address gets a few, and each report is short.
DEMO_MAX_SESSION_SECONDS: Final = 90
DEMO_SESSIONS_PER_IP_HOUR: Final = 2
DEMO_SESSIONS_PER_IP_DAY: Final = 5

# --- SDK protocol -----------------------------------------------------------------------------------

# What one session may consume in total. The SDK sends one segment and one chunk every 5 s and retries a
# chunk's URL twice, so a 600 s session at the ceiling needs about 130 segments and 400 URLs: these leave
# room for that and stop a script holding a session id from being a free upload endpoint.
SESSION_MAX_EVENT_SEGMENTS: Final = 400
SESSION_MAX_MEDIA_URLS: Final = 600
# The same, in bytes. A 600 s session at the ceiling is about 55 MB of video and audio, and about 7 MB of
# replay; a script holding a session id is otherwise a free file store. A media chunk is 5 s of recording
# (about 0.4 MB), and its size is signed into the upload URL, so the limit holds for what S3 stores.
SESSION_MAX_MEDIA_BYTES: Final = 100_000_000
SESSION_MAX_EVENT_BYTES: Final = 64_000_000
MEDIA_CHUNK_MAX_BYTES: Final = 4_000_000

# --- Dashboard input --------------------------------------------------------------------------------

# The origins a project lists: how many, and how long each (scheme, host and port together) may be. The
# database validator on `projects.allowed_origins` says the same, and a test holds the two together.
MAX_ALLOWED_ORIGINS: Final = 50
MAX_ORIGIN_LENGTH: Final = 253
