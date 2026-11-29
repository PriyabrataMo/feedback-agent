"""
A session's ticket can be sent again two ways: the session page's "send ticket" (`retry_session`) and the
delivery log's retry (`retry_delivery`). Either one puts a failed ticket back on its way, so the session page
stops showing the old error and a retry button while the ticket is being sent. A ticket another tracker already
created stays created, and retrying a webhook says nothing about the ticket.
"""

from types import SimpleNamespace
from typing import Any

from tenancy_kit import World
from test_retention import (
    _admin,
    _connection,
    _destination,
    _ended_session,
    _set_status,
    _worker,
)

from app.integrations import manage
from app.state import Services


async def _session(world: World, session_id: str) -> dict[str, Any]:
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row is not None
    return row


async def _to(services: Services, world: World, kind: str) -> str:
    """A destination of `kind`; a tracker's has its connection."""
    connection = await _connection(services, world) if kind != "webhook" else None
    return await _destination(services, world, kind, connection)


async def _dead(
    services: Services, world: World, destination: str, sessions: int = 1
) -> list[tuple[str, str]]:
    """Ended sessions, each with one delivery to `destination`, dead: the worker had nowhere to send it."""
    ids = [await _ended_session(services, world) for _ in range(sessions)]
    await _set_status(world, destination, "error")
    worker = _worker(services, 200)
    while await worker.run_once():  # each one is given up without an attempt
        pass
    await _set_status(world, destination, "active")  # fixed, so worth sending again
    found = []
    for session_id in ids:
        [dead] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
        assert dead["status"] == "dead"
        found.append((session_id, dead["_id"]))
    return found


async def test_retrying_a_dead_tracker_delivery_puts_the_sessions_ticket_back_on_its_way(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    [(session_id, delivery_id)] = await _dead(services, world, await _to(services, world, "linear"))
    failed = await _session(world, session_id)
    assert failed["ticket_status"] == "failed" and failed["ticket_error"]

    await manage.retry_delivery(services, actor, access, world.a.project_id, delivery_id)

    retried = await _session(world, session_id)
    assert (retried["ticket_status"], retried.get("ticket_error")) == ("pending", None)
    delivery = await world.raw["deliveries"].find_one({"_id": delivery_id})
    assert delivery["status"] == "pending"


async def test_the_delivery_log_and_the_session_page_leave_a_retried_ticket_the_same(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    tracker = await _to(services, world, "linear")
    (from_log, delivery_id), (from_page, _) = await _dead(services, world, tracker, sessions=2)

    await manage.retry_delivery(services, actor, access, world.a.project_id, delivery_id)
    page = SimpleNamespace(id=from_page, project_id=world.a.project_id)
    assert await manage.retry_session(services, access, page) == 1

    fields = ("ticket_status", "ticket_error", "ticket_skip_reason")
    log_row, page_row = await _session(world, from_log), await _session(world, from_page)
    assert [log_row.get(f) for f in fields] == [page_row.get(f) for f in fields]


async def test_retrying_one_trackers_delivery_never_takes_back_a_ticket_another_created(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    [(session_id, delivery_id)] = await _dead(services, world, await _to(services, world, "linear"))
    issue = "https://linear.app/acme/issue/ABC-1"
    await world.raw["sessions"].update_one(
        {"_id": session_id},
        {"$set": {"ticket_status": "created", "ticket_url": issue, "ticket_error": None}},
    )

    await manage.retry_delivery(services, actor, access, world.a.project_id, delivery_id)

    row = await _session(world, session_id)
    assert (row["ticket_status"], row["ticket_url"]) == ("created", issue)


async def test_retrying_a_webhook_says_nothing_about_the_ticket(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    [(session_id, delivery_id)] = await _dead(
        services, world, await _to(services, world, "webhook")
    )
    before = await _session(world, session_id)

    await manage.retry_delivery(services, actor, access, world.a.project_id, delivery_id)

    after = await _session(world, session_id)
    fields = ("ticket_status", "ticket_error", "ticket_skip_reason")
    assert [after.get(f) for f in fields] == [before.get(f) for f in fields]
