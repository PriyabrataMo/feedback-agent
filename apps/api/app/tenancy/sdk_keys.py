"""
What the data plane needs to know about a public key, read from the control plane's collections.

A widget request carries a public key and an `Origin`. This module answers two questions for it, both
through narrow system grants (app/db/system_access.py) because no tenant is known yet:

- `resolve(public_key)`: the project the key belongs to, if the key is active, its project is active and
  its organisation is active. Anything else is the same "no such key".
- `touch(public_key, at)`: stamps a key's last use when it starts a session.
- `origin_known(origin)`: whether any project (paused ones too) allows this origin, for the CORS
  preflight, which a browser sends without the key, and so the widget can read a refusal.

Both answers are cached for a short time. These run on every widget request, the answers change only
when an admin edits a project, and a revoked key that keeps working for `CACHE_SECONDS` is an acceptable
price for not reading the database three times per uploaded chunk.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from ..db import Mongo
from .limits import effective_limits
from .origins import normalize_origin
from .tokens import public_key_well_formed

CACHE_SECONDS: Final = 30
CACHE_ENTRIES: Final = 10_000


@dataclass(frozen=True, slots=True)
class KeyedProject:
    org_id: str
    project_id: str
    public_key: str
    allowed_origins: tuple[str, ...]
    max_session_seconds: int
    max_sessions_per_hour: int
    max_sessions_per_month: int
    max_sessions_per_ip_hour: int
    public_demo: bool = False


class _Cache[V]:
    """Answers, including "no", remembered for CACHE_SECONDS; emptied when full, never grown past it."""

    def __init__(self, monotonic: Callable[[], float]):
        self._monotonic = monotonic
        self._entries: dict[str, tuple[float, V]] = {}

    def get(self, key: str) -> tuple[bool, V | None]:
        found = self._entries.get(key)
        if found is None or self._monotonic() - found[0] > CACHE_SECONDS:
            return False, None
        return True, found[1]

    def put(self, key: str, value: V) -> None:
        if len(self._entries) >= CACHE_ENTRIES:
            self._entries.clear()
        self._entries[key] = (self._monotonic(), value)


class SdkKeys:
    def __init__(self, mongo: Mongo, *, monotonic: Callable[[], float] = time.monotonic):
        self._mongo = mongo
        self._projects: _Cache[KeyedProject | None] = _Cache(monotonic)
        self._origins: _Cache[bool] = _Cache(monotonic)

    async def resolve(self, public_key: object) -> KeyedProject | None:
        if not isinstance(public_key, str) or not public_key_well_formed(public_key):
            return None
        hit, cached = self._projects.get(public_key)
        if hit:
            return cached
        project = await self._lookup(public_key)
        self._projects.put(public_key, project)
        return project

    async def _lookup(self, public_key: str) -> KeyedProject | None:
        lookup = self._mongo.system("sdk_key_lookup")
        key = await lookup.coll("project_keys").find_one({"public_key": public_key})
        if key is None or key.get("status") != "active":
            return None
        project = await lookup.coll("projects").find_one(
            {"_id": key["project_id"], "org_id": key["org_id"]}
        )
        if project is None or project.get("status") != "active":
            return None
        org = await lookup.coll("orgs").find_one({"_id": key["org_id"]})
        if org is None or org.get("status") != "active":
            return None
        limits = effective_limits(project.get("limits"))
        return KeyedProject(
            org_id=key["org_id"],
            project_id=project["_id"],
            public_key=public_key,
            allowed_origins=tuple(project.get("allowed_origins") or ()),
            max_session_seconds=limits.max_session_seconds,
            max_sessions_per_hour=limits.max_sessions_per_hour,
            max_sessions_per_month=limits.max_sessions_per_month,
            max_sessions_per_ip_hour=limits.max_sessions_per_ip_hour,
            public_demo=project.get("public_demo") is True,
        )

    async def touch(self, public_key: str, at: datetime) -> None:
        """Stamps the key's last use; called once per started session, not per request."""
        await (
            self._mongo.system("sdk_key_lookup")
            .coll("project_keys")
            .update_one({"public_key": public_key}, {"$set": {"last_used_at": at}})
        )

    async def origin_known(self, origin: object) -> bool:
        normal = normalize_origin(origin)
        if normal is None:
            return False
        hit, cached = self._origins.get(normal)
        if hit:
            return bool(cached)
        found = await (
            self._mongo.system("cors_preflight")
            .coll("projects")
            .find_one({"allowed_origins": normal, "status": {"$ne": "deleting"}})
        )
        # Only a hint for the browser: the request that follows is checked against its own project.
        known = found is not None
        self._origins.put(normal, known)
        return known
