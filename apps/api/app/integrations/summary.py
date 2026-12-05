"""
A title, summary and steps for every ended session, whatever it is connected to.

The delivery worker drafts a session when its first delivery runs, so a project with nothing connected never
got one. This drafts it in the background of the API process: when the session ends (after WORKER_GRACE when a
delivery is queued, if the worker has not drafted it by then), and again when an ended session without a draft
is read, so a crash, a restart or a model outage cannot leave one blank for good. The draft is stored
once and shared (`ensure_draft`): the worker, a retry and this all use the same text, and the model is paid
for once. No collection or index is added; see docs/integrations.md.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import MISSING, fields, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .. import notifications
from ..tenancy import usage
from ..tenancy.recordings import session_of
from ..tenancy.scope import ProjectScope
from ..tickets import TicketDraft
from ..worker.render import build_draft
from ..worker.settings import TicketSettings
from ..worker.summarize import (
    Summary,
    SummaryUnavailable,
    build_facts,
    fallback_summary,
    summarize,
)

log = logging.getLogger("showbug.summary")

# A session with a delivery queued is drafted by the delivery worker within seconds; this leaves it alone that long.
WORKER_GRACE = timedelta(minutes=2)

_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep  # tests replace it

_running: set[str] = set()  # sessions this process is drafting, so a burst of reads starts one call
_tasks: set[asyncio.Task[None]] = (
    set()
)  # a task nobody refers to can be collected before it finishes


# What a stored draft must hold to be rebuilt as it is: the fields TicketDraft has no default for.
_REQUIRED = tuple(f.name for f in fields(TicketDraft) if f.default is f.default_factory is MISSING)


def _is_whole(stored: dict[str, Any]) -> bool:
    return all(name in stored for name in _REQUIRED)


async def _complete(
    views: Any, session_id: str, stored: dict[str, Any], generated: TicketDraft
) -> TicketDraft:
    """
    A draft stored with only some of its fields (a seeded or hand-edited one, or one written before a field
    existed): keep what it holds and fill the rest from `generated`, in the row and in the result, never
    overwriting a stored value.
    """
    missing = {k: v for k, v in generated.to_dict().items() if k not in stored}
    if missing:
        await views.coll("sessions").update_one(
            {"_id": session_id}, {"$set": {f"ticket_draft.{k}": v for k, v in missing.items()}}
        )
    return TicketDraft.from_dict({**generated.to_dict(), **stored})


async def ensure_draft(
    views: Any,
    row: dict[str, Any],
    tickets: TicketSettings,
    client: httpx.AsyncClient,
    *,
    last_try: bool = False,
    on_new: Callable[[TicketDraft], Awaitable[None]] | None = None,
    mongo: Any = None,
) -> TicketDraft:
    """
    Summarise once per session; every destination, retry and reader reuses the stored draft. A model failure
    that may pass raises SummaryUnavailable and stores nothing, unless this is the `last_try`: then the
    fallback is stored, so a ticket still goes out. `on_new` runs once, for whoever stored the draft, and so does the
    usage record of a model's summary when `mongo` is given.
    """
    stored = row.get("ticket_draft")
    if stored and _is_whole(stored):
        return TicketDraft.from_dict(stored)
    session = session_of(row)
    facts = build_facts(session)
    if row.get("ticket_skip_reason") == "empty":  # nothing was reported: no model call to pay for
        summary = fallback_summary(facts)
    else:
        try:
            summary = await summarize(facts, tickets, client)
        except SummaryUnavailable:
            if not last_try:
                raise
            summary = fallback_summary(facts)
    draft = build_draft(
        project_id=row["project_id"],
        org_id=row["org_id"],
        session_id=row["_id"],
        facts=facts,
        summary=summary,
        settings=tickets,
    )
    if stored:  # a partial draft is already there: complete it rather than replace it
        return await _complete(views, row["_id"], stored, draft)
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
        theirs = again.get("ticket_draft") if again else None
        if theirs:  # it may hold only some fields (seeded, or stored before a field existed)
            if _is_whole(theirs):
                return TicketDraft.from_dict(theirs)
            return await _complete(views, row["_id"], theirs, draft)
    else:
        if summary.usage and mongo is not None:
            await _count_summary(mongo, row, summary)
        if on_new is not None:
            await on_new(draft)
    return draft


async def _count_summary(mongo: Any, row: dict[str, Any], summary: Summary) -> None:
    """The `ai.summary` usage event: one per session, with the model's token counts (cost only)."""
    await usage.record_quietly(
        mongo,
        ProjectScope.of_row(row),
        "ai.summary",
        row["_id"],
        at=datetime.now(UTC),
        meta=summary.usage,
        demo=row.get("demo") is True,
    )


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
        # Deliveries draft it in the worker; give that the grace, then draft it here if it has not happened: a
        # delivery that is paused, deferred or failing never gets as far as the draft.
        wait = WORKER_GRACE - (services.clock.now() - row["ended_at"])
        if wait > timedelta(0) and await views.coll("deliveries").count({"session_id": session_id}):
            await _sleep(wait.total_seconds())
            row = await views.coll("sessions").find_one({"_id": session_id})
            if row is None or row.get("ticket_draft"):
                return
        settings = services.settings
        tickets = replace(
            TicketSettings.from_env(openai_api_key=settings.openai_api_key),
            dashboard_base_url=settings.dashboard_base_url,
        )
        await ensure_draft(
            views,
            row,
            tickets,
            state.ticket_http,
            on_new=lambda draft: notifications.report_ready(services, row, draft),
            mongo=services.mongo,
        )
    except SummaryUnavailable as exc:  # it stays pending, and the next read of it tries again
        log.warning("summary for %s not drafted yet: %s", session_id, exc.message)
    except Exception:
        log.exception("summary failed for %s", session_id)
    finally:
        _running.discard(session_id)
