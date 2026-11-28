"""
Deleting a project: deleting an organisation (app/tenancy/lifecycle.py) one level down, the same way and with the
same grace period.

  request  The org's owner, signed in, types the project's slug. The project is marked `deleting` at once, so its
           org no longer sees it (a 404 everywhere) and its widget stops (app/tenancy/sdk_keys.py reads only active
           projects). The audit event `project.deletion_requested` is written in the same transaction.
  purge    After `DELETION_GRACE` the scheduler queues a `purge_project` job (app/tenancy/jobs.py): every object
           under the project's prefix, then every row it owns, the project's own last (`ProjectDb.purge_all`). Its
           audit events stay: the org's audit log is how anyone learns the project existed and who deleted it.
  restore  Until the purge runs an operator can bring the project back as it was: `python -m app.cli
           restore-project <org_id> <project_id>`. Deliveries to its destinations wait meanwhile
           (app/integrations/worker.py) and go out again if it is restored.

No API token can ask for it: it needs an owner, and a token never acts above admin.
"""

import json
import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ..db import Tx
from ..state import Services
from . import audit, lifecycle, projects
from .dashboard_auth import Actor, OrgAccess
from .errors import Invalid, NotFound
from .ids import is_id
from .jobs import purge_project_job
from .lifecycle import DELETION_GRACE
from .scope import OrgScope, ProjectScope
from .storage import TenantStorage

log = logging.getLogger("showbug.lifecycle")


async def request_deletion(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, confirm: object
) -> dict[str, Any]:
    """
    The owner's request. `confirm` must be the project's slug, typed: a copied request cannot delete the wrong one.
    Answers when the project will be purged. A project that is already being deleted is a 404, as for everyone.
    """
    row = await projects.live_row(services, access, project_id)
    if confirm != row["slug"]:
        raise Invalid(
            "confirmation_mismatch", message="Type the project's slug to confirm deleting it."
        )
    scope = ProjectScope(access.scope.org_id, row["_id"])
    now = services.clock.now()
    purge_after = now + DELETION_GRACE

    async def body(tx: Tx) -> bool:
        if not await tx.project(scope).mark_deleting(now=now):
            return False  # another request got there first, or it was just deleted
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="project.deletion_requested",
            at=now,
            meta={"name": row["name"], "purge_after": purge_after},
        )
        return True

    if not await services.mongo.transaction(body):
        raise NotFound()
    # The audit event is the record; this line is for whoever reads the worker's log beside the purge.
    log.info(
        json.dumps(
            {
                "msg": "project deletion requested",
                "org": scope.org_id,
                "project": scope.project_id,
                "by": actor.user_id,
                "purge_after": purge_after,
            },
            default=str,
        )
    )
    return {"status": "deleting", "purgeAfter": purge_after}


async def cancel_deletion(services: Services, org_id: str, project_id: str) -> bool:
    """Operator (`restore-project`): a project comes back, as it was, if its purge has not run. False: it is not deleting."""
    if not (is_id(org_id) and is_id(project_id)):
        return False
    door = services.mongo.system("operator_projects").coll("projects")
    row = await door.find_one({"_id": project_id, "org_id": org_id})
    if row is None or row.get("status") != "deleting":
        return False
    before = row.get("status_before")
    now = services.clock.now()
    res = await door.update_one(
        {"_id": project_id, "org_id": org_id, "status": "deleting"},
        {
            "$set": {
                "status": before if before in ("active", "suspended") else "active",
                "updated_at": now,
            },
            "$unset": {"deleting_at": "", "status_before": ""},
        },
    )
    if res.matched:
        await audit.record(
            services.mongo,
            ProjectScope(org_id, project_id),
            actor_id="cli",
            actor_type="operator",
            action="project.deletion_cancelled",
            at=now,
        )
    return res.matched > 0


# --- the job ---------------------------------------------------------------------------------------------


async def purge_project(services: Services, doc: Mapping[str, Any]) -> bool:
    """
    The `purge_project` job: every object under the project's prefix, then every row it owns, the project's own
    last. Safe to run again: it finds a project that is gone, or one an operator brought back, and leaves it.
    """
    if off := lifecycle._switched_off(services):
        raise off
    scope = ProjectScope.of_row(doc)
    row = (
        await services.mongo.org(OrgScope(scope.org_id))
        .coll("projects")
        .find_one({"_id": scope.project_id}, projection={"status": 1})
    )
    if row is None or row["status"] != "deleting":
        return True
    objects = await lifecycle._storage_call(
        f"project {scope.project_id}", TenantStorage(services.storage, scope).purge()
    )
    rows = await services.mongo.project(scope).purge_all()
    await audit.record(
        services.mongo,
        scope,
        actor_id="purge",
        actor_type="system",
        action="project.purged",
        at=services.clock.now(),
        meta={"objects": objects, "rows": rows},
    )
    log.info(
        json.dumps(
            {
                "msg": "project purged",
                "org": scope.org_id,
                "project": scope.project_id,
                "objects": objects,
                "rows": rows,
            }
        )
    )
    return True


# --- asking for the work ---------------------------------------------------------------------------------


async def queue_purges(services: Services, now: datetime) -> int:
    """Queues the purge of each project whose grace is over. Once a day each: a purge that failed for good is asked again."""
    due = await (
        services.mongo.system("purge_discovery")
        .coll("projects")
        .find(
            {"status": "deleting", "deleting_at": {"$lte": now - DELETION_GRACE}},
            limit=lifecycle.PAGE,
            projection={"_id": 1, "org_id": 1},
        )
    )
    return sum(
        [
            await lifecycle._queue(
                services,
                "purge_discovery",
                {"org_id": r["org_id"], "project_id": r["_id"]},
                purge_project_job(r["_id"], now),
            )
            for r in due
        ]
    )


class Scheduler(lifecycle.Scheduler):
    """The org lifecycle's scheduler, which also asks for the purge of each project that is due."""

    async def tick(self) -> int:
        return await super().tick() + await queue_purges(self._services, self._services.clock.now())
