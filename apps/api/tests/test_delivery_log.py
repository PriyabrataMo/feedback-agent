"""The delivery log explains itself: a test event is in it, marked as a test, and sessions have names."""

from types import SimpleNamespace

import httpx
import pytest
from tenancy_kit import ManualClock, World
from test_integrations import _destination, _ended_session, public

from app.integrations import manage
from app.state import Services
from app.tenancy.dashboard_auth import Actor, org_access
from app.tenancy.errors import NotFound


async def _admin(services: Services, world: World):
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    return actor, await org_access(services, actor, world.a.org_id, "admin")


def _answering(code: int) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(code)))


async def _log(services: Services, world: World, access) -> list[dict]:
    return (await manage.deliveries(services, access, world.a.project_id, {}))["deliveries"]


async def test_a_test_event_is_in_the_log_marked_as_a_test(
    services: Services, world: World, clock: ManualClock
) -> None:
    actor, access = await _admin(services, world)
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    ok = await manage.test(
        services, actor, access, world.a.project_id, hook["_id"], _answering(200), resolve=public
    )
    assert ok["ok"] is True

    rows = await _log(services, world, access)
    assert len(rows) == 1
    row = rows[0]
    assert row["test"] is True and row["status"] == "succeeded" and row["lastCode"] == 200
    assert row["destinationId"] == hook["_id"] and row["sessionTitle"] is None

    # A second test is a second row (the log's key is per session and event, a test has its own).
    clock.advance(seconds=1)  # the log is newest first, by time
    await manage.test(
        services, actor, access, world.a.project_id, hook["_id"], _answering(500), resolve=public
    )
    rows = await _log(services, world, access)
    assert [r["status"] for r in rows] == ["dead", "succeeded"]  # newest first
    assert rows[0]["lastCode"] == 500 and rows[0]["lastError"]


async def test_a_failed_test_is_never_retried_into_the_queue(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    await manage.test(
        services, actor, access, world.a.project_id, hook["_id"], _answering(500), resolve=public
    )
    (dead,) = await _log(services, world, access)
    assert dead["status"] == "dead" and dead["test"]

    with pytest.raises(NotFound):
        await manage.retry_delivery(services, actor, access, world.a.project_id, dead["id"])
    # The session page's "send ticket" is the other way in, and a test event carries the session id "test".
    session = SimpleNamespace(id="test", project_id=world.a.project_id)
    await manage.retry_session(services, access, session)
    assert (await world.raw["deliveries"].find_one({"_id": dead["id"]}))["status"] == "dead"
    assert await world.raw["deliveries"].count_documents({"status": "pending", "test": True}) == 0


async def test_the_log_names_each_session_by_its_title(services: Services, world: World) -> None:
    _, access = await _admin(services, world)
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    titled = await _ended_session(services, world)
    summarised = await _ended_session(services, world)
    unnamed = await _ended_session(services, world)
    sessions = world.raw["sessions"]
    await sessions.update_one({"_id": titled}, {"$set": {"ticket_draft": {"title": "Pay fails"}}})
    await sessions.update_one(
        {"_id": summarised}, {"$set": {"summary": "The user clicked Pay. Nothing happened."}}
    )

    by_session = {r["sessionId"]: r["sessionTitle"] for r in await _log(services, world, access)}
    assert by_session == {
        titled: "Pay fails",
        summarised: "The user clicked Pay",
        unnamed: None,
    }


async def test_retry_now_makes_a_waiting_delivery_due_and_so_does_the_sessions_retry(
    services: Services, world: World, clock: ManualClock
) -> None:
    """A delivery put back for an hour can be sent now, from the log or from the session page."""
    from datetime import timedelta

    actor, access = await _admin(services, world)
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    held = await _destination(
        services, world, "webhook", url="https://hooks.example/held", events=["session.completed"]
    )
    await world.raw["destinations"].update_one({"_id": held["_id"]}, {"$set": {"status": "paused"}})
    session_id = await _ended_session(services, world)
    later = clock.now() + timedelta(hours=1)
    await world.raw["deliveries"].update_many(
        {"session_id": session_id}, {"$set": {"next_attempt_at": later, "attempts": 1}}
    )
    rows = {r["destination_id"]: r for r in await world.raw["deliveries"].find().to_list(None)}

    shown = await manage.retry_delivery(
        services, actor, access, world.a.project_id, rows[hook["_id"]]["_id"]
    )
    assert shown["status"] == "pending" and shown["nextAttemptAt"] == clock.now()

    await world.raw["deliveries"].update_one(
        {"_id": rows[hook["_id"]]["_id"]}, {"$set": {"next_attempt_at": later}}
    )
    session = SimpleNamespace(id=session_id, project_id=world.a.project_id)
    assert await manage.retry_session(services, access, session) == 1
    due = {
        r["destination_id"]: r["next_attempt_at"]
        for r in await world.raw["deliveries"].find().to_list(None)
    }
    assert due[hook["_id"]] == clock.now()
    assert due[held["_id"]] == later  # a paused destination keeps holding its reports
