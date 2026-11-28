"""
Erasing what was recorded. A session goes from the outside in: its objects in storage first, then, in
one transaction, its rows and an audit event. If storage fails nothing else has changed and the same
request can be sent again; if the transaction fails the objects are already gone and the retry finds
nothing left to remove.
"""

import logging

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


async def delete_session(
    services: Services, actor: Actor, access: OrgAccess, storage: StorageProvider, session: Session
) -> None:
    """Deletes the session's recording and replay, its rows and its delivery log, and says so in the audit log."""
    scope = ProjectScope(access.scope.org_id, session.project_id)
    try:
        objects = await TenantStorage(storage, scope).purge(f"{session.prefix}/")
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
