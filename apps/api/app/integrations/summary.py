"""
A title, summary and steps for every ended session, whatever it is connected to.

The delivery worker drafts a session when its first delivery runs, so a project with nothing connected never
got one. This drafts it in the background of the API process: when the session ends, and again when an ended
session without a draft is read, so a crash or a restart cannot leave one blank for good. The draft is stored
once and shared (`ensure_draft`): the worker, a retry and this all use the same text, and the model is paid
for once. No collection or index is added; see docs/integrations.md.
"""

import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx

from ..tenancy.recordings import session_of
from ..tenancy.scope import ProjectScope
from ..tickets import TicketDraft
from ..worker.render import build_draft
from ..worker.settings import TicketSettings
from ..worker.summarize import build_facts, summarize

log = logging.getLogger("showbug.summary")

# A session with a delivery queued is drafted by the delivery worker within seconds; this leaves it alone that long.
WORKER_GRACE = timedelta(minutes=2)

_running: set[str] = set()  # sessions this process is drafting, so a burst of reads starts one call
_tasks: set[asyncio.Task[None]] = (
    set()
)  # a task nobody refers to can be collected before it finishes


async def ensure_draft(
    views: Any, row: dict[str, Any], tickets: TicketSettings, client: httpx.AsyncClient
) -> TicketDraft:
    """Summarise once per session; every destination, retry and reader reuses the stored draft."""
    if row.get("ticket_draft"):
        return TicketDraft.from_dict(row["ticket_draft"])
    session = session_of(row)
    facts = build_facts(session)
    summary = await summarize(facts, tickets, client)
    draft = build_draft(
        project_id=row["project_id"],
        org_id=row["org_id"],
        session_id=row["_id"],
        facts=facts,
        summary=summary,
        settings=tickets,
    )
    res = await views.coll("sessions").update_one(
        {"_id": row["_id"], "ticket_draft": None},
        {
            "$set": {
                "ticket_draft": draft.to_dict(),
                "summary": draft.summary,
                "repro_steps": draft.repro_steps,
            }
        },
    )
    if res.matched == 0:  # another worker summarised first: use theirs
        again = await views.coll("sessions").find_one({"_id": row["_id"]})
        if again and again.get("ticket_draft"):
            return TicketDraft.from_dict(again["ticket_draft"])
    return draft


def start(state: Any, scope: ProjectScope, session_id: str) -> None:
    """Draft this session in the background unless it has a draft or one is on its way. Never raises."""
    if session_id in _running:
        return
    _running.add(session_id)
    task = asyncio.create_task(_run(state, scope, session_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _run(state: Any, scope: ProjectScope, session_id: str) -> None:
    try:
        services = state.services
        views = services.mongo.project(scope)
        row = await views.coll("sessions").find_one({"_id": session_id})
        if row is None or row.get("status") != "ended" or row.get("ticket_draft"):
            return
        # Deliveries draft it in the worker; step in only if that has not happened for a while.
        recent = services.clock.now() - row["ended_at"] < WORKER_GRACE
        if recent and await views.coll("deliveries").count({"session_id": session_id}):
            return
        settings = services.settings
        tickets = replace(
            TicketSettings.from_env(openai_api_key=settings.openai_api_key),
            dashboard_base_url=settings.dashboard_base_url,
        )
        await ensure_draft(views, row, tickets, state.ticket_http)
    except Exception:
        log.exception("summary failed for %s", session_id)
    finally:
        _running.discard(session_id)
