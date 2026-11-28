"""
Deleting a project (app/tenancy/project_deletion.py): an organisation's owner deletes one of its projects, it
disappears for everyone at once, and after a grace period the worker erases its objects and rows, leaving the
org's audit trail. It is deleting an organisation (tests/test_lifecycle.py) one level down, so these tests follow
that file's shape: the request's rules, the data layer's purge, the scheduler, the job through a real worker,
restore, the kill switch, and that nothing of another project or tenant is touched. The database is real.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import (
    MemoryStorage,
    ScriptedRealtime,
    api_client,
    bearer,
    make_platform_app,
    sdk_headers,
)
from mongo_spy import CommandSpy
from pymongo import AsyncMongoClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import WriteError
from tenancy_kit import NOW, FakeProject, ManualClock, World, add_member

from app import api_models as m
from app.db import MIGRATIONS, Mongo, TenancyViolation
from app.db.migrate import apply_pending
from app.db.scoped import _PROJECT_ORDER, MAX_TIME_MS
from app.integrations.destinations import seal, storable
from app.integrations.queue import new_delivery
from app.integrations.worker import DeliveryWorker
from app.main import create_app
from app.state import Services
from app.tenancy import lifecycle, project_deletion, projects
from app.tenancy.ids import new_id
from app.tenancy.jobs import JobError, finalize_job, purge_project_job
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import ProjectScope
from app.tenancy.sdk_keys import SdkKeys

DAY = timedelta(days=1)
ORIGIN = "https://app.example.com"


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


async def public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def worker_for(
    services: Services,
    handler: Callable[[httpx.Request], httpx.Response] = lambda _request: httpx.Response(500),
) -> DeliveryWorker:
    transport = httpx.MockTransport(handler)
    return DeliveryWorker(
        services, client=httpx.AsyncClient(transport=transport), owner="w1", resolve=public
    )


def refused(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """The answer is the API's one error shape with this code. Returns the error, for what else a test checks."""
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code, error
    assert response.headers.get("cache-control") == "no-store"
    return error


def project_url(world: World, project_id: str | None = None, suffix: str = "") -> str:
    return f"/api/v1/orgs/{world.a.org_id}/projects/{project_id or world.a.project_id}{suffix}"


async def slug(world: World, project_id: str | None = None) -> str:
    row = await world.raw["projects"].find_one({"_id": project_id or world.a.project_id})
    return str(row["slug"])


async def delete(
    client: httpx.AsyncClient,
    world: World,
    token: str,
    project_id: str | None = None,
    **body: Any,
) -> httpx.Response:
    sent = body or {"confirm": await slug(world, project_id)}
    return await client.request(
        "DELETE", project_url(world, project_id), json=sent, headers=bearer(token)
    )


async def request_deletion(client: httpx.AsyncClient, world: World) -> None:
    assert (await delete(client, world, world.a.token)).status_code == 202


async def add_destination(services: Services, world: World, project_id: str | None = None) -> dict:
    """A webhook destination of alpha's project, sealed the way the API seals it."""
    scope = ProjectScope(world.a.org_id, project_id or world.a.project_id)
    now = services.clock.now()
    row: dict[str, Any] = {
        "_id": new_id("dst"),
        "org_id": scope.org_id,
        "project_id": scope.project_id,
        "kind": "webhook",
        "status": "active",
        "auth": "secret",
        "account": {"name": "test"},
        "config": {"url": "https://hooks.example/in", "events": ["session.completed"]},
        "health": {"failures": 0},
        "created_at": now,
        "updated_at": now,
    }
    row["secret_enc"] = seal(services.secrets, row, "webhook", "webhook-secret-value")
    await services.mongo.project(scope).coll("destinations").insert_one(storable(row))
    return row


async def end_a_session(services: Services, world: World) -> str:
    """A session of alpha's first project that ends now, queueing its delivery in the same transaction."""
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    store = MongoSessions(services.mongo, scope, services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/cart",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    transcript = [{"role": "user", "text": "The pay button does nothing", "at": 1}]
    assert await store.end(session_id, transcript=transcript, context=None, usage=None)
    return session_id


async def fill_project(services: Services, world: World, storage: MemoryStorage) -> dict[str, int]:
    """Gives alpha's first project one row in every collection it owns, and objects. Returns the counts."""
    a = world.a
    scope = ProjectScope(a.org_id, a.project_id)
    views = services.mongo.project(scope)
    dest = await add_destination(services, world)
    await views.coll("deliveries").insert_one(
        new_delivery(dest, a.session_ids[1], "session.completed", NOW)
    )
    # due in a month, so no worker runs it before the purge removes it
    await views.coll("jobs").insert_one(finalize_job(a.session_ids[1], NOW, delay=30 * DAY))
    await world.raw["oauth_states"].insert_one(
        {
            "_id": "a" * 64,
            "org_id": a.org_id,
            "project_id": a.project_id,
            "user_id": a.user_id,
            "provider": "linear",
            "created_at": NOW,
            "expires_at": NOW + DAY,
        }
    )
    for part in ("media/000000.webm", "events/000000.ndjson"):
        storage.objects[f"{a.org_id}/{a.project_id}/{a.session_ids[1]}/{part}"] = (b"x", "x")
    return await views.count_all()


# --- the data layer ----------------------------------------------------------------------------------------


async def test_marking_a_project_deleting_happens_once_and_remembers_what_it_was(
    world: World,
) -> None:
    a = world.a
    views = world.mongo.project(a.project)
    stamp = NOW + timedelta(minutes=5)
    assert await views.mark_deleting(now=stamp) is True
    stored = await world.raw["projects"].find_one({"_id": a.project_id})
    assert (stored["status"], stored["status_before"]) == ("deleting", "active")
    assert (stored["deleting_at"], stored["updated_at"]) == (stamp, stamp)
    assert await views.mark_deleting() is False  # it is deleting already
    # a project that was paused keeps saying so, so a restore can put it back that way
    await world.raw["projects"].update_one(
        {"_id": a.project2_id}, {"$set": {"status": "suspended"}}
    )
    assert await world.mongo.project(a.project2).mark_deleting() is True
    assert (await world.raw["projects"].find_one({"_id": a.project2_id}))[
        "status_before"
    ] == "suspended"
    # nothing of another org's changed
    for project_id in (world.b.project_id, world.b.project2_id):
        assert (await world.raw["projects"].find_one({"_id": project_id}))["status"] == "active"


async def test_a_project_scope_cannot_mark_a_project_of_another_org(world: World) -> None:
    stranger = world.mongo.project(FakeProject(world.b.org_id, world.a.project_id))
    assert await stranger.mark_deleting() is False
    assert (await world.raw["projects"].find_one({"_id": world.a.project_id}))["status"] == "active"


async def test_two_owners_pressing_delete_at_once_start_one_deletion(world: World) -> None:
    views = world.mongo.project(world.a.project)
    results = await asyncio.gather(*(views.mark_deleting() for _ in range(10)))
    assert results.count(True) == 1 and results.count(False) == 9


async def test_a_purge_needs_the_deleting_mark_and_removes_what_the_project_owns_and_no_more(
    services: Services, world: World, storage: MemoryStorage
) -> None:
    a, b = world.a, world.b
    before = await fill_project(services, world, storage)
    assert set(before) == {*_PROJECT_ORDER, "projects"}  # everything it owns, and nothing else
    seeded = {
        "usage_counters": 1,
        "jobs": 1,
        "deliveries": 1,
        "oauth_states": 1,
        "destinations": 1,
        "sessions": 3,
        "project_keys": 1,
        "projects": 1,
    }
    assert {name: before[name] for name in seeded} == seeded
    # whatever else a project owns (a feature adds a collection to the purge now and then) is empty here
    assert not [name for name in before if name not in seeded and before[name]]
    views = world.mongo.project(a.project)
    others = {
        "second": await world.mongo.project(a.project2).count_all(),
        "bravo": await world.mongo.project(b.project).count_all(),
        "bravo2": await world.mongo.project(b.project2).count_all(),
    }
    audit_before = await world.raw["audit_events"].count_documents({"org_id": a.org_id})

    with pytest.raises(TenancyViolation):  # active
        await views.purge_all()
    await world.raw["projects"].update_one({"_id": a.project_id}, {"$set": {"status": "suspended"}})
    with pytest.raises(TenancyViolation):  # paused is not deleted either
        await views.purge_all()
    await world.raw["projects"].update_one({"_id": a.project_id}, {"$set": {"status": "active"}})
    assert await views.count_all() == before  # the refused purges deleted nothing

    assert await views.mark_deleting() is True
    assert await views.purge_all() == before
    assert set((await views.count_all()).values()) == {0}
    # its audit events stay: that is how anyone learns the project existed
    assert await world.raw["audit_events"].count_documents({"org_id": a.org_id}) == audit_before
    assert await world.raw["audit_events"].count_documents({"project_id": a.project_id}) == 1
    assert await world.mongo.project(a.project2).count_all() == others["second"]
    assert await world.mongo.project(b.project).count_all() == others["bravo"]
    assert await world.mongo.project(b.project2).count_all() == others["bravo2"]
    assert await world.raw["orgs"].count_documents({"_id": a.org_id}) == 1
    # safe to run again, e.g. after a crash half way through
    assert set((await views.purge_all()).values()) == {0}


async def test_a_purge_never_removes_a_project_that_was_brought_back_while_it_ran(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last delete names `deleting` too: a restore that lands after the status check leaves the row."""
    a = world.a
    views = world.mongo.project(a.project)
    assert await views.mark_deleting()
    original = AsyncCollection.delete_many

    async def restore_first(self: AsyncCollection, *args: Any, **kwargs: Any) -> Any:
        if (
            self.name == "sessions"
        ):  # the check has passed, and now an operator brings the project back
            await world.raw["projects"].update_one(
                {"_id": a.project_id}, {"$set": {"status": "active"}}
            )
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "delete_many", restore_first)
    deleted = await views.purge_all()
    monkeypatch.undo()
    assert deleted["projects"] == 0
    assert (await world.raw["projects"].find_one({"_id": a.project_id}))["status"] == "active"


async def test_a_project_purge_deletes_children_before_its_row_and_tags_every_command(
    world: World, spy: CommandSpy
) -> None:
    """Stopped half way, a purge must never leave rows that point at a parent which is gone."""
    a = world.a
    views = world.mongo.project(a.project)
    assert await views.mark_deleting()
    spy.reset()
    await views.purge_all()
    events = spy.on(world.mongo.db_name)
    deleted = [e.collection for e in events if e.command == "delete"]
    assert deleted == [*_PROJECT_ORDER, "projects"]  # each once, in this order, the project last
    assert "audit_events" not in deleted
    for parent in ("destinations", "sessions"):  # a delivery names its destination and its session
        assert deleted.index("deliveries") < deleted.index(parent)
    assert deleted.index("jobs") < deleted.index("sessions")  # a finalize job names its session
    assert {e.comment for e in events} == {f"t={a.org_id}/{a.project_id}"}
    assert {e.max_time_ms for e in events if e.command == "find"} == {MAX_TIME_MS}


# --- the owner's request ------------------------------------------------------------------------------------


async def test_the_owner_deletes_a_project_and_it_is_gone_for_everyone_at_once(
    client: httpx.AsyncClient, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    a = world.a
    with caplog.at_level(logging.INFO, logger="showbug.lifecycle"):
        response = await delete(client, world, a.token)
    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"status", "purgeAfter"} and body["status"] == "deleting"
    m.ProjectDeletion.model_validate(body)  # the document describes what the route answers
    assert datetime.fromisoformat(body["purgeAfter"]) == NOW + lifecycle.DELETION_GRACE
    row = await world.raw["projects"].find_one({"_id": a.project_id})
    assert (row["status"], row["deleting_at"], row["status_before"]) == ("deleting", NOW, "active")
    event = await world.raw["audit_events"].find_one({"action": "project.deletion_requested"})
    assert (
        event["actor"] == {"type": "user", "id": a.user_id} and event["project_id"] == a.project_id
    )
    assert event["meta"] == {
        "name": f"Project {a.project_id}",
        "purge_after": NOW + lifecycle.DELETION_GRACE,
    }
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "showbug.lifecycle"]
    assert {
        "msg": "project deletion requested",
        "org": a.org_id,
        "project": a.project_id,
    }.items() <= (lines[0].items())
    assert lines[0]["by"] == a.user_id

    headers = bearer(a.token)
    # nobody sees it any more, the owner included
    listed = (await client.get(f"/api/v1/orgs/{a.org_id}/projects", headers=headers)).json()
    assert [p["id"] for p in listed["projects"]] == [a.project2_id]
    for suffix in ("", "/keys", "/origins", "/integrations", "/integrations/deliveries"):
        refused(
            await client.get(project_url(world, suffix=suffix), headers=headers), 404, "not_found"
        )
    refused(
        await client.patch(project_url(world), json={"name": "Back"}, headers=headers),
        404,
        "not_found",
    )
    refused(
        await client.post(project_url(world, suffix="/keys"), json={}, headers=headers),
        404,
        "not_found",
    )
    refused(await delete(client, world, a.token), 404, "not_found")  # asking again
    # the other project and the other org carry on
    assert (await client.get(project_url(world, a.project2_id), headers=headers)).status_code == 200
    assert (await world.raw["projects"].find_one({"_id": world.b.project_id}))["status"] == "active"


async def test_deleting_needs_the_slug_typed_and_changes_nothing_without_it(
    client: httpx.AsyncClient, world: World
) -> None:
    org_slug = (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["slug"]
    for body in (
        {"x": 1},
        {"confirm": "wrong"},
        {"confirm": None},
        {"confirm": 5},
        {"confirm": (await slug(world)).upper()},
        {"confirm": org_slug},  # a copied request for the organisation
    ):
        error = refused(
            await delete(client, world, world.a.token, **body), 422, "confirmation_mismatch"
        )
        assert "project" in error["message"]
    assert (await world.raw["projects"].find_one({"_id": world.a.project_id}))["status"] == "active"
    assert (
        await world.raw["audit_events"].count_documents({"action": "project.deletion_requested"})
        == 0
    )


async def test_only_a_signed_in_owner_may_delete_a_project(
    client: httpx.AsyncClient, world: World
) -> None:
    admin = await add_member(world.raw, world.a, "admin")
    member = await add_member(world.raw, world.a, "member")
    viewer = await add_member(world.raw, world.a, "viewer")
    for who in (admin, member, viewer):
        refused(await delete(client, world, who.token), 403, "forbidden")
    refused(await delete(client, world, world.b.token), 404, "not_found")  # another org's owner
    refused(
        await client.request("DELETE", project_url(world), json={"confirm": await slug(world)}),
        401,
        "unauthenticated",
    )
    created = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "ci", "scopes": ["projects:write", "org:write", "keys:write"]},
        headers=bearer(world.a.token),
    )
    error = refused(await delete(client, world, created.json()["token"]), 403, "session_required")
    assert (
        error["code"] == "session_required"
    )  # a token never acts above admin, so never as the owner
    assert (await world.raw["projects"].find_one({"_id": world.a.project_id}))["status"] == "active"
    assert (
        await world.raw["audit_events"].count_documents({"action": "project.deletion_requested"})
        == 0
    )


async def test_an_unknown_foreign_or_malformed_project_is_a_404_and_a_suspended_org_a_403(
    client: httpx.AsyncClient, world: World
) -> None:
    owner = world.a.token
    for project_id in ("prj_nothing", world.b.project_id, "a b", "x" * 80):
        sent = await client.request(
            "DELETE",
            f"/api/v1/orgs/{world.a.org_id}/projects/{project_id}",
            json={"confirm": "anything"},
            headers=bearer(owner),
        )
        refused(sent, 404, "not_found")
    assert (await world.raw["projects"].find_one({"_id": world.b.project_id}))["status"] == "active"
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "suspended"}})
    refused(await delete(client, world, owner), 403, "org_suspended")


async def test_two_owners_asking_at_once_start_one_deletion(
    client: httpx.AsyncClient, world: World
) -> None:
    second = await add_member(world.raw, world.a, "owner", "second")
    answers = await asyncio.gather(
        delete(client, world, world.a.token), delete(client, world, second.token)
    )
    assert sorted(r.status_code for r in answers) == [202, 404]
    assert (
        await world.raw["audit_events"].count_documents({"action": "project.deletion_requested"})
        == 1
    )


async def test_a_paused_project_can_be_deleted_and_a_tenants_edit_can_never_reach_deleting(
    client: httpx.AsyncClient, world: World
) -> None:
    headers = bearer(world.a.token)
    for status in ("deleting", "removed"):
        error = await client.patch(project_url(world), json={"status": status}, headers=headers)
        refused(error, 422, "invalid_status")
    assert (
        await client.patch(project_url(world), json={"status": "suspended"}, headers=headers)
    ).status_code == 200
    await request_deletion(client, world)
    row = await world.raw["projects"].find_one({"_id": world.a.project_id})
    assert (row["status"], row["status_before"]) == ("deleting", "suspended")


async def test_a_deleted_project_does_not_count_against_the_limit_and_its_name_can_be_used_again(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(projects, "MAX_PROJECTS", 2)
    headers = bearer(world.a.token)
    orgs = f"/api/v1/orgs/{world.a.org_id}/projects"
    await world.raw["projects"].update_one(
        {"_id": world.a.project_id}, {"$set": {"name": "Shop", "slug": "shop"}}
    )
    refused(
        await client.post(orgs, json={"name": "One more", "allowedOrigins": []}, headers=headers),
        409,
        "project_limit",
    )
    await request_deletion(client, world)
    again = await client.post(orgs, json={"name": "Shop", "allowedOrigins": []}, headers=headers)
    assert again.status_code == 201, again.text
    assert again.json()["slug"].startswith(
        "shop-"
    )  # the old row still holds the plain slug until its purge


async def test_the_sessions_of_a_deleted_project_cannot_be_reached(
    client: httpx.AsyncClient, world: World
) -> None:
    a = world.a
    headers = bearer(a.token)
    org = f"/api/v1/orgs/{a.org_id}/sessions"
    before = {s["id"] for s in (await client.get(org, headers=headers)).json()["sessions"]}
    assert set(a.session_ids) | {a.session2_id} <= before
    await request_deletion(client, world)
    after = {s["id"] for s in (await client.get(org, headers=headers)).json()["sessions"]}
    assert after == {a.session2_id}  # the other project's, and none of the deleted one's
    refused(
        await client.get(f"{org}?project={a.project_id}", headers=headers), 422, "invalid_project"
    )
    ended = a.session_ids[1]
    for method, suffix in (
        ("GET", ""),
        ("GET", "/events"),
        ("GET", "/media"),
        ("POST", "/ticket/retry"),
        ("DELETE", ""),
    ):
        refused(
            await client.request(method, f"{org}/{ended}{suffix}", headers=headers),
            404,
            "not_found",
        )
    assert (await client.get(f"{org}/{a.session2_id}", headers=headers)).status_code == 200


# --- the widget -----------------------------------------------------------------------------------------------


@pytest.mark.blocking_data_plane
async def test_the_widget_of_a_deleted_project_stops_and_its_origin_is_forgotten(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    now = [0.0]
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo, monotonic=lambda: now[0])
    async with api_client(app) as client:
        created = await client.post(
            f"/api/v1/orgs/{world.a.org_id}/projects",
            json={"name": "Checkout", "allowedOrigins": [ORIGIN]},
            headers=bearer(world.a.token),
        )
        project_id, key = created.json()["id"], created.json()["keys"][0]["publicKey"]
        sdk = sdk_headers(key, origin=ORIGIN)
        started = await client.post("/api/v1/sessions", json={"url": f"{ORIGIN}/cart"}, headers=sdk)
        assert started.status_code == 201, started.text
        session_id = started.json()["sessionId"]
        assert (await client.options("/api/v1/sessions", headers={"Origin": ORIGIN})).headers[
            "access-control-allow-origin"
        ] == ORIGIN

        deleted = await client.request(
            "DELETE",
            project_url(world, project_id),
            json={"confirm": created.json()["slug"]},
            headers=bearer(world.a.token),
        )
        assert deleted.status_code == 202
        now[0] = 31.0  # the resolver remembers an answer for 30 seconds, by design

        gone = await client.post("/api/v1/sessions", json={}, headers=sdk)
        assert gone.status_code == 401 and gone.json() == {"error": "invalid_key"}
        # no project allows the origin any more, so a browser's preflight is not approved either
        assert "access-control-allow-origin" not in gone.headers
        preflight = await client.options("/api/v1/sessions", headers={"Origin": ORIGIN})
        assert preflight.headers["access-control-allow-origin"] == ""
        # the page that was recording can no longer upload to the session it had
        chunk = {"seq": 0, "events": [{"type": 4}]}
        upload = await client.post(f"/api/v1/sessions/{session_id}/events", json=chunk, headers=sdk)
        assert upload.status_code == 401 and upload.json() == {"error": "invalid_key"}


# --- the deliveries --------------------------------------------------------------------------------------------


async def test_what_was_to_be_sent_for_a_deleted_project_waits_and_goes_out_if_it_is_restored(
    client: httpx.AsyncClient, services: Services, world: World, clock: ManualClock
) -> None:
    await add_destination(services, world)
    session_id = await end_a_session(services, world)
    await request_deletion(client, world)
    seen: list[httpx.Request] = []

    def ok(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    worker = worker_for(services, ok)
    assert await worker.run_once()  # it is claimed, and put back unsent
    [row] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert row["status"] == "pending" and row["attempts"] == 0 and seen == []
    assert row["next_attempt_at"] == NOW + timedelta(hours=1)
    assert not await worker.run_once()  # and it is not due again for an hour

    assert await project_deletion.cancel_deletion(services, world.a.org_id, world.a.project_id)
    clock.advance(hours=1, seconds=1)
    assert await worker.run_once()
    [row] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert row["status"] == "succeeded" and len(seen) == 1


# --- asking for the work, and the purge itself ---------------------------------------------------------------


async def test_a_purge_is_queued_only_once_the_grace_is_over_and_once_a_day(
    client: httpx.AsyncClient, services: Services, world: World, clock: ManualClock
) -> None:
    await request_deletion(client, world)
    clock.set(NOW + lifecycle.DELETION_GRACE - timedelta(seconds=1))
    assert await project_deletion.queue_purges(services, clock.now()) == 0
    clock.advance(seconds=1)
    assert await project_deletion.queue_purges(services, clock.now()) == 1
    assert (
        await project_deletion.queue_purges(services, clock.now()) == 0
    )  # asked again: queued once
    job = await world.raw["jobs"].find_one({"kind": "purge_project"})
    assert (job["org_id"], job["project_id"]) == (world.a.org_id, world.a.project_id)
    assert job["key"].startswith(f"purge_project:{world.a.project_id}:")
    clock.advance(days=1)  # a purge that failed for good is asked for again tomorrow
    assert await project_deletion.queue_purges(services, clock.now()) == 1
    # a project that is not deleting is never asked about
    assert await world.raw["jobs"].count_documents({"project_id": world.a.project2_id}) == 0


async def test_the_scheduler_asks_for_the_orgs_work_and_for_the_projects_purges(
    client: httpx.AsyncClient, services: Services, world: World, clock: ManualClock
) -> None:
    await world.raw["sessions"].update_many({}, {"$set": {"status": "ended"}})  # nothing to abandon
    await request_deletion(client, world)
    scheduler = project_deletion.Scheduler(services)
    assert await scheduler.tick() == 2  # alpha's and bravo's expiry, and no purge yet
    clock.advance(days=7, seconds=1)
    assert await scheduler.tick() == 3  # the purge once its grace is over, and a new day's expiry
    assert await world.raw["jobs"].count_documents({"kind": "purge_project"}) == 1
    assert await scheduler.tick() == 0


async def test_the_worker_purges_a_deleted_project_and_nothing_of_another(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    a, b = world.a, world.b
    await world.raw["sessions"].update_many({}, {"$set": {"status": "ended"}})  # nothing to abandon
    # bravo's project has the same slug, and a sibling project's id extends this one's: neither may be touched
    await world.raw["projects"].update_one(
        {"_id": b.project_id}, {"$set": {"slug": await slug(world)}}
    )
    storage.objects[f"{a.org_id}/{a.project_id}0/ses_1/media/000000.webm"] = (b"x", "x")
    for org, project in ((a, a.project2_id), (b, b.project_id), (b, b.project2_id)):
        storage.objects[f"{org.org_id}/{project}/ses_1/media/000000.webm"] = (b"x", "x")
        storage.objects[f"{org.org_id}/{project}/ses_1/final/events.json.gz"] = (b"x", "x")
    before = await fill_project(services, world, storage)
    others = {
        project: await services.mongo.project(FakeProject(org.org_id, project)).count_all()
        for org, project in ((a, a.project2_id), (b, b.project_id), (b, b.project2_id))
    }
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    assert await project_deletion.Scheduler(services).tick() >= 1
    worker = worker_for(services)

    with caplog.at_level(logging.INFO):
        while await worker.run_once():
            pass

    assert set((await services.mongo.project(a.project).count_all()).values()) == {0}
    assert not [k for k in storage.objects if k.startswith(f"{a.org_id}/{a.project_id}/")]
    assert len(storage.objects) == 1 + 3 * 2 + 1 - 1  # the sibling's, and the other projects'
    assert f"{a.org_id}/{a.project_id}0/ses_1/media/000000.webm" in storage.objects
    for project, counts in others.items():
        org = a if project == a.project2_id else b
        assert await services.mongo.project(FakeProject(org.org_id, project)).count_all() == counts
    assert (await world.raw["projects"].find_one({"_id": b.project_id}))["status"] == "active"
    assert (
        await world.raw["jobs"].count_documents({"kind": "purge_project"}) == 0
    )  # its own row went too

    events = await world.raw["audit_events"].find({"project_id": a.project_id}).to_list(None)
    assert sorted(e["action"] for e in events) == [
        "project.created",
        "project.deletion_requested",
        "project.purged",
    ]
    purged = next(e for e in events if e["action"] == "project.purged")
    assert purged["actor"] == {"type": "system", "id": "purge"}
    assert purged["meta"]["objects"] == 2
    # everything it had, and the purge job's own row, which belongs to the project as well
    assert purged["meta"]["rows"] == {**before, "jobs": before["jobs"] + 1}
    messages = [r.getMessage() for r in caplog.records]
    assert any('"msg": "project purged"' in text for text in messages), messages
    assert any(
        '"kind": "purge_project"' in text and '"outcome": "done"' in text for text in messages
    ), messages


async def test_an_operator_brings_the_project_back_as_it_was_and_the_queued_purge_leaves_it(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
) -> None:
    a = world.a
    key = f"{a.org_id}/{a.project_id}/ses_1/media/000000.webm"
    storage.objects[key] = (b"x", "x")
    await world.raw["projects"].update_one({"_id": a.project_id}, {"$set": {"status": "suspended"}})
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    assert await project_deletion.queue_purges(services, clock.now()) == 1  # queued, and then...
    assert await project_deletion.cancel_deletion(services, a.org_id, a.project_id) is True
    row = await world.raw["projects"].find_one({"_id": a.project_id})
    assert row["status"] == "suspended"  # as it was: it had been paused
    assert "deleting_at" not in row and "status_before" not in row
    event = await world.raw["audit_events"].find_one({"action": "project.deletion_cancelled"})
    assert (
        event["actor"] == {"type": "operator", "id": "cli"} and event["project_id"] == a.project_id
    )
    worker = worker_for(services)
    assert await worker.run_once()  # ...the job finds a project that is not deleting and leaves it
    assert key in storage.objects and await world.raw["sessions"].count_documents(
        {"project_id": a.project_id}
    )
    assert (await world.raw["jobs"].find_one({"kind": "purge_project"}))["status"] == "succeeded"
    # it is not waiting any more, and ids that are not a project's are no restore
    assert await project_deletion.cancel_deletion(services, a.org_id, a.project_id) is False
    for org_id, project_id in (
        (a.org_id, "prj_nothing"),
        (world.b.org_id, a.project_id),  # another org's id for it
        ("a b", a.project_id),
        (a.org_id, "../x"),
    ):
        assert await project_deletion.cancel_deletion(services, org_id, project_id) is False
    # and the owner sees it again, and can use its keys
    clock.set(NOW)  # the owner's dashboard token lasts a week: it has not expired in this story
    listed = (await client.get(f"/api/v1/orgs/{a.org_id}/projects", headers=bearer(a.token))).json()
    assert a.project_id in [p["id"] for p in listed["projects"]]


async def test_a_purge_that_cannot_reach_storage_deletes_no_row_and_finishes_on_the_retry(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = world.a
    storage.objects[f"{a.org_id}/{a.project_id}/ses_1/media/000000.webm"] = (b"x", "x")
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    await project_deletion.queue_purges(services, clock.now())

    async def refuse(key: str) -> None:
        raise RuntimeError("the bucket is down")

    monkeypatch.setattr(storage, "delete", refuse)
    worker = worker_for(services)
    assert await worker.run_once()
    job = await world.raw["jobs"].find_one({"kind": "purge_project"})
    assert job["status"] == "pending" and job["last_error"] == "storage is unavailable"
    assert (await world.raw["projects"].find_one({"_id": a.project_id}))["status"] == "deleting"
    assert await world.raw["sessions"].count_documents({"project_id": a.project_id}) > 0

    monkeypatch.undo()
    clock.set(job["next_attempt_at"])
    assert await worker.run_once()
    assert await world.raw["projects"].count_documents({"_id": a.project_id}) == 0
    assert not [k for k in storage.objects if k.startswith(f"{a.org_id}/{a.project_id}/")]


async def test_with_the_switch_off_a_queued_purge_deletes_nothing_and_runs_once_it_is_on(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
) -> None:
    a = world.a
    key = f"{a.org_id}/{a.project_id}/ses_1/media/000000.webm"
    storage.objects[key] = (b"x", "x")
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    await project_deletion.queue_purges(services, clock.now())
    off = replace(services, settings=replace(services.settings, lifecycle=False))

    doc = {
        **purge_project_job(a.project_id, clock.now()),
        "org_id": a.org_id,
        "project_id": a.project_id,
    }
    with pytest.raises(JobError, match="switched off"):
        await project_deletion.purge_project(off, doc)
    worker = worker_for(off)
    while await worker.run_once():
        pass
    row = await world.raw["jobs"].find_one({"kind": "purge_project"})
    assert row["status"] == "pending" and row["last_error"] == "lifecycle jobs are switched off"
    assert key in storage.objects and await services.mongo.project(a.project).count_all()

    clock.set(row["next_attempt_at"])
    while await worker_for(services).run_once():
        pass
    assert await world.raw["projects"].count_documents({"_id": a.project_id}) == 0
    assert key not in storage.objects


def test_the_operator_command_is_documented() -> None:
    from app import cli

    assert cli.__doc__ and "restore-project <org_id> <project_id>" in cli.__doc__


# --- the migration ---------------------------------------------------------------------------------------------


async def test_the_migration_only_adds_so_the_build_still_running_keeps_working(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    from app.tenancy.jobs import expire_job, new_job, purge_job

    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await apply_pending(database, [mig for mig in MIGRATIONS if mig.version < "0009"])

    def job(doc: dict[str, Any]) -> dict[str, Any]:
        return {**doc, "org_id": "org_legacy", "project_id": "prj_legacy"}

    # what the running build writes: its three job kinds, and a project in any of its three statuses
    for doc in (
        new_job("finalize", "finalize:ses_1", NOW, session_id="ses_1"),
        expire_job("org_legacy", NOW),
        purge_job("org_legacy", NOW),
    ):
        await database["jobs"].insert_one(job(doc))
    with pytest.raises(WriteError):  # the kind this build adds is not known before the migration
        await database["jobs"].insert_one(job(purge_project_job("prj_legacy", NOW)))

    assert "0009" in await apply_pending(database, MIGRATIONS)

    await database["jobs"].insert_one(job(purge_project_job("prj_legacy", NOW)))
    with pytest.raises(WriteError):  # and the enum is still an enum
        await database["jobs"].insert_one(job({**new_job("expire", "x:1", NOW), "kind": "wipe"}))
    for doc in (
        new_job("finalize", "finalize:ses_2", NOW, session_id="ses_2"),
        expire_job("org_other", NOW),
        purge_job("org_other", NOW),
    ):
        await database["jobs"].insert_one(job(doc))  # the old kinds are accepted as they were
    row = {
        "_id": "prj_legacy",
        "org_id": "org_legacy",
        "name": "Legacy",
        "slug": "legacy",
        "status": "deleting",
        "allowed_origins": [],
        "review_required": False,
        "created_at": NOW,
    }
    await database["projects"].insert_one(
        row
    )  # a deleting project needs no field the old build lacks
    await database["projects"].update_one(
        {"_id": "prj_legacy"}, {"$set": {"deleting_at": NOW, "status_before": "active"}}
    )
    index = (await database["projects"].index_information())["deleting_due"]
    assert index["key"] == [("deleting_at", 1)]
    assert index["partialFilterExpression"] == {"status": "deleting"}
    # the lookup the scheduler makes can use it: only projects that are deleting are in it
    plan = (
        await database["projects"]
        .find({"status": "deleting", "deleting_at": {"$lte": NOW}})
        .explain()
    )
    assert "deleting_due" in json.dumps(plan["queryPlanner"]["winningPlan"])
