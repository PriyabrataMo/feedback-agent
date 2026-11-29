"""
Erasing what was recorded. A session goes from the outside in: its objects in storage first, then, in
one transaction, its rows and an audit event. If storage fails nothing else has changed and the same
request can be sent again; if the transaction fails the objects are already gone and the retry finds
nothing left to remove.

A session still recording is first set `cancelled`, so the API signs no new upload URL and writes no more
replay events for it. A chunk PUT through a URL signed before that (they live UPLOAD_URL_SECONDS) can still
land after the purge, so the prefix is purged once more after that, by a task in this process. If the API
restarts inside that window such an object stays, under a prefix no row points to, until its project or
organisation is purged or the bucket's lifecycle rule expires it (docs/tenancy.md).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Final

from ..db import TenancyViolation, Tx
from ..sessions import Session
from ..state import Services
from ..storage import StorageProvider
from . import audit
from .dashboard_auth import Actor, OrgAccess
from .errors import DomainError, NotFound
from .scope import ProjectScope
from .storage import TenantStorage

log = logging.getLogger(__name__)

UPLOAD_URL_SECONDS: Final = 300  # what routes/sdk.py signs an upload URL for
# The last upload URL has expired by then, and an upload started just before had time to finish.
LATE_PURGE_SECONDS: Final = UPLOAD_URL_SECONDS + 60

_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep  # tests replace it
_late: set[asyncio.Task[None]] = set()  # a task nobody refers to can be collected before it runs


async def delete_session(
    services: Services, actor: Actor, access: OrgAccess, storage: StorageProvider, session: Session
) -> None:
    """Deletes the session's recording and replay, its rows and its delivery log, and says so in the audit log."""
    scope = ProjectScope(access.scope.org_id, session.project_id)
    store = TenantStorage(storage, scope)
    live = session.status == "active"
    if live:  # no new upload URL or replay events from here on
        now = services.clock.now()
        await (
            services.mongo.project(scope)
            .coll("sessions")
            .update_one(
                {"_id": session.id, "status": "active"},
                {"$set": {"status": "cancelled", "cancelled_at": now}},
            )
        )
    try:
        objects = await store.purge(f"{session.prefix}/")
    except TenancyViolation:
        raise  # a session row that points outside its own project is a bug, not an outage
    except Exception:
        log.exception("could not remove the objects of session %s", session.id)
        raise DomainError("storage_unavailable", status=502) from None
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        views = tx.project(scope)
        await views.coll("deliveries").delete_many({"session_id": session.id})
        await views.coll("comments").delete_many({"session_id": session.id})
        if not await views.coll("sessions").delete_one({"_id": session.id}):
            raise NotFound()  # another request deleted it first
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="session.deleted",
            at=now,
            target={"session_id": session.id},
            meta={"status": session.status, "objects": objects},
        )

    await services.mongo.transaction(body)
    if live:
        task = asyncio.create_task(_purge_late(store, session.id, f"{session.prefix}/"))
        _late.add(task)
        task.add_done_callback(_late.discard)


async def _purge_late(store: TenantStorage, session_id: str, prefix: str) -> None:
    """Best effort: what an upload URL signed before the delete stored after it. Lost on a restart."""
    await _sleep(LATE_PURGE_SECONDS)
    try:
        if late := await store.purge(prefix):
            log.info("removed %d objects stored after session %s was deleted", late, session_id)
    except Exception:
        log.exception("could not remove late objects of deleted session %s", session_id)
