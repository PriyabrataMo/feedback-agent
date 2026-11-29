"""
Connections: an org connects Linear or GitHub once, and each project's destination sends through it. Covers
the routes and roles, how destinations are made, disconnecting everywhere, credentials the provider refuses,
the delivery worker using a connection (and refreshing its token), OAuth, and sessions that end while a
destination is paused or before one exists.
"""

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import ManualClock, World, add_member
from test_integrations import _connection, _destination, _ended_session, _worker, public

from app.integrations import connections, manage
from app.integrations.destinations import open_
from app.state import Services
from app.tenancy.dashboard_auth import Actor, org_access
from app.tenancy.errors import Invalid
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import ProjectScope

LINEAR_KEY = "lin_api_secret_key"


def linear_provider(seen: list[str] | None = None, *, refuse: bool = False):
    """A Linear that knows the viewer and creates issues. `seen` collects the Authorization of each call."""
    created: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request.headers.get("Authorization", ""))
        if refuse:
            return httpx.Response(401)
        body = json.loads(request.content)
        if "issueCreate" in body["query"]:
            created.append(body["variables"]["input"]["id"])
            number = len(created)
            issue = {
                "id": body["variables"]["input"]["id"],
                "identifier": f"ENG-{number}",
                "url": f"https://linear.app/acme/issue/ENG-{number}",
            }
            return httpx.Response(
                200, json={"data": {"issueCreate": {"success": True, "issue": issue}}}
            )
        return httpx.Response(
            200,
            json={
                "data": {"organization": {"id": "o1", "name": "Acme"}, "viewer": {"name": "Ann"}}
            },
        )

    handler.created = created  # type: ignore[attr-defined]
    return handler


def is_hook(request: httpx.Request) -> bool:
    """A webhook goes to the address the host resolved to, with the name in `Host`."""
    return request.headers.get("Host") == "hooks.example"


async def _admin(services: Services, world: World):
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    return actor, await org_access(services, actor, world.a.org_id, "admin")


async def _ended(services: Services, world: World, project_id: str) -> str:
    store = MongoSessions(
        services.mongo, ProjectScope(world.a.org_id, project_id), services.clock.now(), 600
    )
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/pay",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    transcript = [{"role": "user", "text": "Pay does nothing", "at": 1}]
    assert await store.end(session_id, transcript=transcript, context=None, usage=None)
    return session_id


async def _rows(world: World, name: str, **filter_: Any) -> list[dict]:
    return await world.raw[name].find(filter_).to_list(None)


# --- the routes -----------------------------------------------------------------------------------


async def test_connect_once_then_send_two_projects_through_it(
    services: Services, world: World
) -> None:
    app = make_platform_app(services)
    app.state.ticket_http = httpx.AsyncClient(transport=httpx.MockTransport(linear_provider()))
    base = f"/api/v1/orgs/{world.a.org_id}"
    owner = bearer(world.a.token)
    viewer = await add_member(world.raw, world.a, "viewer")
    async with api_client(app) as client:
        made = await client.post(
            f"{base}/connections/linear/api-key", json={"apiKey": LINEAR_KEY}, headers=owner
        )
        assert made.status_code == 201, made.text
        conn = made.json()
        assert (conn["kind"], conn["auth"], conn["status"]) == ("linear", "api_key", "active")
        assert conn["account"]["name"] == "Acme" and LINEAR_KEY not in made.text

        # Everyone in the org sees connections; only an admin makes them.
        listed = await client.get(f"{base}/connections", headers=bearer(viewer.token))
        assert [c["id"] for c in listed.json()["connections"]] == [conn["id"]]
        assert LINEAR_KEY not in listed.text and "secret_enc" not in listed.text
        refused = await client.post(
            f"{base}/connections/linear/api-key",
            json={"apiKey": LINEAR_KEY},
            headers=bearer(viewer.token),
        )
        assert_error(refused, 403, "forbidden")

        for project in (world.a.project_id, world.a.project2_id):
            dest = await client.post(
                f"{base}/projects/{project}/integrations",
                json={
                    "kind": "linear",
                    "connectionId": conn["id"],
                    "teamId": "team-1",
                    "teamName": "Core",
                },
                headers=owner,
            )
            assert dest.status_code == 201, dest.text
            body = dest.json()
            assert body["status"] == "active" and body["connection"]["id"] == conn["id"]
            assert body["account"]["name"] == "Acme" and body["config"]["team_name"] == "Core"

        used = (await client.get(f"{base}/connections", headers=owner)).json()["connections"][0][
            "usedBy"
        ]
        assert sorted(u["projectId"] for u in used) == sorted(
            [world.a.project_id, world.a.project2_id]
        )
        assert all(u["projectName"].startswith("Project ") for u in used)

        # Another organisation cannot see or use it.
        other = f"/api/v1/orgs/{world.b.org_id}"
        assert_error(await client.get(f"{other}/connections", headers=owner), 404, "not_found")


async def test_a_destination_needs_a_connection_of_its_own_kind_that_works(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    linear_conn = await _connection(services, world, "linear")
    broken = await _connection(services, world, "linear", status="error")
    project = world.a.project_id

    async def make(**body: Any) -> dict:
        return await manage.create_tracker(services, actor, access, project, body)

    with pytest.raises(Invalid) as mismatch:
        await make(kind="github", connectionId=linear_conn["_id"], repo="acme/shop")
    assert mismatch.value.code == "connection_mismatch"
    with pytest.raises(Invalid) as unavailable:
        await make(kind="linear", connectionId=broken["_id"], teamId="t")
    assert unavailable.value.code == "connection_unavailable"
    with pytest.raises(Invalid):
        await make(
            kind="linear", connectionId=linear_conn["_id"], repo="acme/shop"
        )  # a GitHub field
    with pytest.raises(Invalid):
        await make(kind="webhook", connectionId=linear_conn["_id"])
    from app.tenancy.errors import NotFound

    with pytest.raises(NotFound):
        await make(kind="linear", connectionId="con_nobody", teamId="t")
    foreign = {**linear_conn, "_id": new_id("con"), "org_id": world.b.org_id}
    await world.raw["connections"].insert_one({k: v for k, v in foreign.items()})
    with pytest.raises(NotFound):  # another organisation's connection looks like none
        await make(kind="linear", connectionId=foreign["_id"], teamId="t")
    assert await world.raw["destinations"].count_documents({}) == 0

    # Without a team it waits in setup, and choosing one makes it active.
    waiting = await make(kind="linear", connectionId=linear_conn["_id"])
    assert waiting["status"] == "setup"
    ready = await manage.update(
        services, actor, access, project, waiting["id"], {"teamId": "team-9"}
    )
    assert ready["status"] == "active" and ready["config"]["team_id"] == "team-9"
    audit = await _rows(world, "audit_events", action="integration.connected")
    assert audit and audit[0]["meta"]["connection_id"] == linear_conn["_id"]


# --- sending through a connection -----------------------------------------------------------------


async def test_every_project_sends_through_the_one_connections_credentials(
    services: Services, world: World
) -> None:
    conn = await _connection(services, world, "linear")
    for project in (world.a.project_id, world.a.project2_id):
        await _destination(services, world, "linear", conn, project, team_id="team-1", label_ids=[])
        await _ended(services, world, project)
    seen: list[str] = []
    provider = linear_provider(seen)
    worker = _worker(services, provider)
    assert await worker.run_once() and await worker.run_once()
    assert len(provider.created) == 2  # type: ignore[attr-defined]
    assert set(seen) == {"linear-secret-value"}  # the connection's key, for both projects
    rows = await _rows(world, "deliveries")
    assert {r["status"] for r in rows} == {"succeeded"} and {r["project_id"] for r in rows} == {
        world.a.project_id,
        world.a.project2_id,
    }


async def test_disconnecting_removes_every_destination_sending_through_it(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    oauth = await _connection(services, world, "linear", auth="oauth")
    kept = await _connection(services, world, "linear")
    for project in (world.a.project_id, world.a.project2_id):
        await _destination(services, world, "linear", oauth, project, team_id="team-1")
        await _ended(services, world, project)
    survivor = await _destination(services, world, "linear", kept, team_id="team-2")
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    revoked: list[httpx.Request] = []

    def linear(request: httpx.Request) -> httpx.Response:
        revoked.append(request)
        return httpx.Response(200)

    http = httpx.AsyncClient(transport=httpx.MockTransport(linear))
    await connections.disconnect(services, actor, access, oauth["_id"], http)

    assert [r["_id"] for r in await _rows(world, "connections")] == [kept["_id"]]
    assert sorted(r["_id"] for r in await _rows(world, "destinations")) == sorted(
        [survivor["_id"], hook["_id"]]
    )
    cancelled = await _rows(world, "deliveries", status="cancelled")
    assert len(cancelled) == 2  # what was waiting for the removed destinations, in both projects
    assert [r.url.path for r in revoked] == ["/oauth/revoke"]  # an OAuth grant is revoked at Linear
    removed = await _rows(world, "audit_events", action="integration.removed")
    assert {r["project_id"] for r in removed} == {world.a.project_id, world.a.project2_id}
    done = await world.raw["audit_events"].find_one({"action": "connection.removed"})
    assert done["meta"]["destinations"] == 2

    # A later report is not sent to the removed ones.
    await _ended(services, world, world.a.project_id)
    queued = await _rows(world, "deliveries", status="pending")
    assert {r["destination_id"] for r in queued} == {survivor["_id"], hook["_id"]}


async def test_a_key_is_only_forgotten_not_revoked_and_the_audit_log_says_who(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    conn = await _connection(services, world, "linear")
    calls: list[httpx.Request] = []
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200))
    )
    await connections.disconnect(services, actor, access, conn["_id"], http)
    assert calls == []
    event = await world.raw["audit_events"].find_one({"action": "connection.removed"})
    assert (
        event["actor"]["id"] == world.a.user_id and event["target"]["connection_id"] == conn["_id"]
    )


# --- credentials the provider refuses ----------------------------------------------------------------


async def test_a_test_is_remembered_and_refused_credentials_stop_everything_using_them(
    services: Services, world: World, clock: ManualClock
) -> None:
    actor, access = await _admin(services, world)
    conn = await _connection(services, world, "linear")
    dest = await _destination(services, world, "linear", conn, team_id="team-1")
    session_id = await _ended_session(services, world)

    ok = await connections.test(
        services,
        actor,
        access,
        conn["_id"],
        httpx.AsyncClient(transport=httpx.MockTransport(linear_provider())),
    )
    assert ok["ok"] is True
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert row["status"] == "active" and row["health"]["last_test"]["ok"] is True

    refused = httpx.AsyncClient(transport=httpx.MockTransport(linear_provider(refuse=True)))
    bad = await connections.test(services, actor, access, conn["_id"], refused)
    assert bad["ok"] is False and bad["code"] == 401
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert row["status"] == "error" and row["health"]["last_test"]["ok"] is False

    # The destination reads as needing a reconnect, and its delivery fails at once, visibly, without trying.
    shown = (await manage.overview(services, access, world.a.project_id))["destinations"]
    assert shown[0]["status"] == "error" and shown[0]["connection"]["status"] == "error"
    worker = _worker(services, lambda _r: pytest.fail("a refused connection must not be tried"))
    assert await worker.run_once()
    [delivery] = await _rows(world, "deliveries", destination_id=dest["_id"])
    assert delivery["status"] == "dead" and "reconnected" in delivery["last_error"]
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["ticket_status"] == "failed"

    # Once it passes again, retrying the report sends it.
    good = httpx.AsyncClient(transport=httpx.MockTransport(linear_provider()))
    assert (await connections.test(services, actor, access, conn["_id"], good))["ok"]
    assert (await world.raw["connections"].find_one({"_id": conn["_id"]}))["status"] == "active"
    assert (
        await manage.retry_session(
            services, access, SimpleNamespace(id=session_id, project_id=world.a.project_id)
        )
        == 1
    )
    assert await _worker(services, linear_provider()).run_once()
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_status"] == "created"


async def test_a_delivery_the_provider_refuses_marks_the_connection_not_just_one_destination(
    services: Services, world: World, clock: ManualClock
) -> None:
    conn = await _connection(services, world, "linear")
    await _destination(services, world, "linear", conn, world.a.project_id, team_id="team-1")
    other = await _destination(
        services, world, "linear", conn, world.a.project2_id, team_id="team-2"
    )
    await _ended(services, world, world.a.project_id)
    worker = _worker(services, linear_provider(refuse=True))
    for _ in range(3):  # a refusal is permanent after three tries
        assert await worker.run_once()
        clock.advance(hours=7)
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert row["status"] == "error" and "rejected" in row["health"]["last_error"]
    # The other project's destination is untouched but now reads as needing the connection fixed.
    assert (await world.raw["destinations"].find_one({"_id": other["_id"]}))["status"] == "active"
    _, access = await _admin(services, world)
    shown = (await manage.overview(services, access, world.a.project2_id))["destinations"]
    assert shown[0]["status"] == "error"


async def test_a_destination_without_a_connection_fails_visibly(
    services: Services, world: World
) -> None:
    dest = await _destination(services, world, "linear", team_id="team-1")
    await world.raw["destinations"].update_one(
        {"_id": dest["_id"]}, {"$unset": {"connection_id": ""}}
    )
    await _ended_session(services, world)
    assert await _worker(services, lambda _r: pytest.fail("nowhere to send")).run_once()
    [delivery] = await _rows(world, "deliveries")
    assert delivery["status"] == "dead" and "not connected to an account" in delivery["last_error"]


# --- Linear OAuth ----------------------------------------------------------------------------------


async def test_a_linear_token_refreshed_for_one_delivery_is_kept_for_the_rest(
    services: Services, world: World, clock: ManualClock
) -> None:
    from dataclasses import replace

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    now = services.clock.now()
    conn = await _connection(
        services, world, "linear", auth="oauth", token_expires_at=now + timedelta(seconds=30)
    )
    conn_row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    await world.raw["connections"].update_one(
        {"_id": conn["_id"]},
        {
            "$set": {
                "refresh_enc": services.secrets.seal(
                    "refresh-1", context=f"{conn_row['org_id']}/connection/{conn['_id']}/refresh"
                )
            }
        },
    )
    await _destination(services, world, "linear", conn, world.a.project_id, team_id="team-1")
    await _destination(services, world, "linear", conn, world.a.project2_id, team_id="team-1")
    await _ended(services, world, world.a.project_id)
    await _ended(services, world, world.a.project2_id)
    refreshes = 0
    used: list[str] = []

    def linear(request: httpx.Request) -> httpx.Response:
        nonlocal refreshes
        if request.url.path == "/oauth/token":
            refreshes += 1
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "access_token": "lin_oauth_fresh",
                    "refresh_token": "refresh-2",
                    "expires_in": 3600,
                },
            )
        used.append(request.headers["Authorization"])
        return linear_provider()(request)

    worker = _worker(services, linear)
    assert await worker.run_once() and await worker.run_once()
    assert (
        refreshes == 1 and used.count("Bearer lin_oauth_fresh") >= 2
    )  # the second delivery found it fresh
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert row["token_expires_at"] > now + timedelta(minutes=30)
    assert "lin_oauth_fresh" not in json.dumps(row, default=str)


async def _expired_oauth(services: Services, world: World) -> dict:
    """A Linear OAuth connection whose access token expired an hour ago; its refresh token is good."""
    now = services.clock.now()
    conn = await _connection(
        services, world, "linear", auth="oauth", token_expires_at=now - timedelta(hours=1)
    )
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    context = f"{row['org_id']}/connection/{conn['_id']}/refresh"
    await world.raw["connections"].update_one(
        {"_id": conn["_id"]},
        {"$set": {"refresh_enc": services.secrets.seal("refresh-1", context=context)}},
    )
    return conn


def _linear_with_refresh(refreshes: list[int], *, refuse_refresh: bool = False):
    """A Linear that refuses every access token but the one its token endpoint hands out."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            refreshes.append(1)
            if refuse_refresh:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "access_token": "lin_oauth_fresh",
                    "refresh_token": "refresh-2",
                    "expires_in": 3600,
                },
            )
        if request.headers["Authorization"] != "Bearer lin_oauth_fresh":
            return httpx.Response(401)
        return linear_provider()(request)

    return handler


async def test_testing_a_linear_connection_whose_access_token_expired_refreshes_it(
    services: Services, world: World
) -> None:
    from dataclasses import replace

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    conn = await _expired_oauth(services, world)
    await _destination(services, world, "linear", conn, world.a.project_id, team_id="team-1")
    refreshes: list[int] = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(_linear_with_refresh(refreshes)))
    actor, access = await _admin(services, world)

    result = await connections.test(services, actor, access, conn["_id"], http)
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert result["ok"] is True and row["status"] == "active" and len(refreshes) == 1
    assert row["token_expires_at"] > services.clock.now()
    # The pickers use the fresh token, and the report goes out with it, with no second refresh.
    picked = await connections.options(services, access, conn["_id"], {}, http)
    assert picked["teams"] == []
    await _ended(services, world, world.a.project_id)
    assert await _worker(services, _linear_with_refresh(refreshes)).run_once()
    [delivery] = await _rows(world, "deliveries")
    assert delivery["status"] == "succeeded" and len(refreshes) == 1


async def test_a_linear_token_refused_before_its_expiry_is_refreshed_once_and_tried_again(
    services: Services, world: World
) -> None:
    from dataclasses import replace

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    conn = await _expired_oauth(services, world)
    later = services.clock.now() + timedelta(
        hours=1
    )  # Linear says it expires later; it refuses it now
    await world.raw["connections"].update_one(
        {"_id": conn["_id"]}, {"$set": {"token_expires_at": later}}
    )
    refreshes: list[int] = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(_linear_with_refresh(refreshes)))
    actor, access = await _admin(services, world)
    result = await connections.test(services, actor, access, conn["_id"], http)
    assert result["ok"] is True and len(refreshes) == 1


async def test_a_linear_connection_is_in_error_only_once_the_refresh_is_refused_too(
    services: Services, world: World
) -> None:
    from dataclasses import replace

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    conn = await _expired_oauth(services, world)
    refreshes: list[int] = []
    linear = _linear_with_refresh(refreshes, refuse_refresh=True)
    http = httpx.AsyncClient(transport=httpx.MockTransport(linear))
    actor, access = await _admin(services, world)
    result = await connections.test(services, actor, access, conn["_id"], http)
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert result["ok"] is False and len(refreshes) == 1
    assert row["status"] == "error" and "refused the authorization" in row["health"]["last_error"]


async def test_connecting_the_same_workspace_again_renews_the_connection(
    services: Services, world: World
) -> None:
    from dataclasses import replace
    from urllib.parse import parse_qs, urlsplit

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    actor, access = await _admin(services, world)
    grants = iter(["lin_oauth_one", "lin_oauth_two"])

    def linear(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"access_token": next(grants), "refresh_token": "r", "expires_in": 3600},
            )
        return linear_provider()(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(linear))
    first = None
    for start_from in (
        None,
        world.a.project_id,
    ):  # from the org's settings, then from a project's page
        started = await connections.start_oauth(services, actor, access, "linear", start_from)
        state = parse_qs(urlsplit(started["url"]).query)["state"][0]
        done = await connections.complete_oauth(
            services, actor, {"provider": "linear", "state": state, "code": "c"}, http
        )
        assert done["projectId"] == start_from
        first = first or done["connectionId"]
        assert done["connectionId"] == first
    rows = await _rows(world, "connections")
    assert len(rows) == 1  # one workspace, one connection
    assert open_(services.secrets, rows[0], "secret_enc", "token") == "lin_oauth_two"
    assert [
        e["action"]
        for e in await _rows(world, "audit_events")
        if e["action"].startswith("connection.")
    ] == [
        "connection.created",
        "connection.renewed",
    ]


async def test_a_project_the_state_names_must_be_the_orgs(services: Services, world: World) -> None:
    from dataclasses import replace

    from app.tenancy.errors import NotFound

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    actor, access = await _admin(services, world)
    with pytest.raises(NotFound):
        await connections.start_oauth(services, actor, access, "linear", world.b.project_id)


# --- a paused destination holds reports, and a session can be sent to what it missed ----------------------


async def test_a_paused_destination_holds_reports_until_it_is_resumed(
    services: Services, world: World, clock: ManualClock
) -> None:
    actor, access = await _admin(services, world)
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    await manage.update(
        services, actor, access, world.a.project_id, hook["_id"], {"status": "paused"}
    )
    await _ended_session(services, world)
    [held] = await _rows(world, "deliveries")
    assert held["status"] == "pending"  # not dropped

    sent: list[httpx.Request] = []
    worker = _worker(services, lambda r: sent.append(r) or httpx.Response(200))
    assert await worker.run_once()  # it looks, finds the destination paused and puts it back
    clock.advance(minutes=11)
    assert await worker.run_once() and sent == []
    [held] = await _rows(world, "deliveries")
    assert held["status"] == "pending" and held["attempts"] == 0  # looking is not an attempt

    await manage.update(
        services, actor, access, world.a.project_id, hook["_id"], {"status": "active"}
    )
    assert await worker.run_once()
    assert len(sent) == 1
    assert (await _rows(world, "deliveries"))[0]["status"] == "succeeded"


async def test_a_session_that_ended_before_anything_was_connected_can_be_sent_afterwards(
    services: Services, world: World
) -> None:
    _, access = await _admin(services, world)
    session_id = await _ended_session(services, world)
    session = SimpleNamespace(id=session_id, project_id=world.a.project_id)
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_status"] == "skipped"
    assert await manage.retry_session(services, access, session) == 0  # nowhere to send it yet

    await _destination(services, world, "linear", team_id="team-1")
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    assert await manage.retry_session(services, access, session) == 2
    assert (
        await manage.retry_session(services, access, session) == 0
    )  # a second click queues nothing more
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_status"] == "pending"

    provider = linear_provider()
    worker = _worker(services, lambda r: httpx.Response(200) if is_hook(r) else provider(r))
    assert await worker.run_once() and await worker.run_once()  # the issue and the webhook
    assert not await worker.run_once()
    assert await _rows(world, "deliveries", status="succeeded", kind="linear")
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_status"] == "created"
    assert len(provider.created) == 1  # type: ignore[attr-defined]


async def test_a_late_retry_does_not_open_a_second_github_issue_once_the_delivery_row_expired(
    services: Services, world: World
) -> None:
    """Succeeded rows go after 30 days; the session itself still says which issue it made."""
    _, access = await _admin(services, world)
    await _destination(services, world, "github", repo="acme/shop", labels=[])
    other = await _destination(services, world, "github", repo="acme/other", labels=[])
    session_id = await _ended_session(services, world)
    await world.raw["deliveries"].delete_many({"session_id": session_id})  # expired
    await world.raw["sessions"].update_one(
        {"_id": session_id},
        {"$set": {"ticket_status": "created", "ticket_external_id": "acme/shop#7"}},
    )
    session = SimpleNamespace(id=session_id, project_id=world.a.project_id)
    assert await manage.retry_session(services, access, session) == 1
    [queued] = await _rows(world, "deliveries", session_id=session_id)
    assert queued["destination_id"] == other["_id"]


async def test_a_session_lists_every_issue_it_made(services: Services, world: World) -> None:
    _, access = await _admin(services, world)
    await _destination(services, world, "linear", team_id="team-1")
    await _destination(services, world, "github", repo="acme/shop", labels=[])
    session_id = await _ended_session(services, world)

    def providers(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            if request.method == "GET":
                return httpx.Response(200, json=[])
            return httpx.Response(
                201, json={"number": 7, "html_url": "https://github.com/acme/shop/issues/7"}
            )
        return linear_provider()(request)

    worker = _worker(services, providers)
    assert await worker.run_once() and await worker.run_once()
    found = await manage.tickets_of(
        services, access, SimpleNamespace(id=session_id, project_id=world.a.project_id)
    )
    assert {t["kind"]: (t["externalId"], t["url"]) for t in found} == {
        "linear": ("ENG-1", "https://linear.app/acme/issue/ENG-1"),
        "github": ("acme/shop#7", "https://github.com/acme/shop/issues/7"),
    }


async def test_a_session_says_while_a_second_tracker_is_still_on_its_way(
    services: Services, world: World, clock: ManualClock
) -> None:
    """The ticket status turns `created` at the first issue: the count of trackers still to go tells the page to keep looking."""
    _, access = await _admin(services, world)
    await _destination(services, world, "linear", team_id="team-1")
    await _destination(services, world, "github", repo="acme/shop", labels=[])
    session_id = await _ended_session(services, world)
    session = SimpleNamespace(id=session_id, project_id=world.a.project_id)
    github_answers = [
        httpx.Response(503),
        httpx.Response(
            201, json={"number": 7, "html_url": "https://github.com/acme/shop/issues/7"}
        ),
    ]

    def providers(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            if request.method == "GET":
                return httpx.Response(200, json=[])
            return github_answers.pop(0)
        return linear_provider()(request)

    assert await manage.tickets_on_the_way(services, access, session) == 2
    worker = _worker(services, providers)
    assert await worker.run_once() and await worker.run_once()  # Linear's issue, GitHub refused
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_status"] == "created"
    assert [t["kind"] for t in await manage.tickets_of(services, access, session)] == ["linear"]
    assert await manage.tickets_on_the_way(services, access, session) == 1

    clock.advance(hours=7)
    assert await worker.run_once()  # GitHub's retry
    assert {t["kind"] for t in await manage.tickets_of(services, access, session)} == {
        "linear",
        "github",
    }
    assert await manage.tickets_on_the_way(services, access, session) == 0


async def test_a_tracker_that_lands_while_the_session_is_read_is_never_lost(
    services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The session page stops looking once nothing is on its way. A tracker that lands between listing the issues
    and counting what is still to go must be in one of the two, or the page stops with its issue missing until a
    reload (seen on preprod: Linear and GitHub landed a second apart, right as the page read the session).
    """
    from app.routes import org_sessions

    await _destination(services, world, "linear", team_id="team-1")
    await _destination(services, world, "github", repo="acme/shop", labels=[])
    session_id = await _ended_session(services, world)
    await world.raw["sessions"].update_one(
        {"_id": session_id}, {"$set": {"summary_status": "ready"}}
    )

    def providers(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            if request.method == "GET":
                return httpx.Response(200, json=[])
            return httpx.Response(
                201, json={"number": 7, "html_url": "https://github.com/acme/shop/issues/7"}
            )
        return linear_provider()(request)

    worker = _worker(services, providers)
    assert await worker.run_once()  # the first tracker's issue; the other is still on its way
    landed = False

    def then_the_other_lands(read: Any) -> Any:
        """The first of the two reads, after which the worker sends the other tracker's issue."""

        async def reading(*args: Any) -> Any:
            nonlocal landed
            found = await read(*args)
            if not landed:
                landed = True
                assert await worker.run_once()
            return found

        return reading

    monkeypatch.setattr(org_sessions, "tickets_of", then_the_other_lands(manage.tickets_of))
    monkeypatch.setattr(
        org_sessions, "tickets_on_the_way", then_the_other_lands(manage.tickets_on_the_way)
    )
    async with api_client(make_platform_app(services)) as client:
        got = await client.get(
            f"/api/v1/orgs/{world.a.org_id}/sessions/{session_id}", headers=bearer(world.a.token)
        )
    assert got.status_code == 200, got.text
    assert landed
    detail = got.json()
    # Both trackers made an issue: each is listed, or still counted, so the page looks again.
    assert len(detail["tickets"]) + detail["ticketsPending"] >= 2, (
        detail["tickets"],
        detail["ticketsPending"],
    )


# --- small things the QA found -----------------------------------------------------------------------


async def test_an_error_that_was_overcome_is_no_longer_shown(
    services: Services, world: World, clock: ManualClock
) -> None:
    _, access = await _admin(services, world)
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    await _ended_session(services, world)
    answers = [httpx.Response(503), httpx.Response(200)]
    worker = _worker(services, lambda _r: answers.pop(0))
    assert await worker.run_once()
    health = (await manage.overview(services, access, world.a.project_id))["destinations"][0][
        "health"
    ]
    assert health["lastError"] and health["lastErrorAt"]
    clock.advance(hours=7)
    assert await worker.run_once()
    health = (await manage.overview(services, access, world.a.project_id))["destinations"][0][
        "health"
    ]
    assert health["lastError"] is None and health["lastOkAt"]


async def test_every_event_stamps_its_time_the_same_way_and_the_ticket_event_is_snake_case(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    hook = await _destination(
        services,
        world,
        "webhook",
        url="https://hooks.example/in",
        events=["session.completed", "ticket.created"],
    )
    seen: list[dict[str, Any]] = []

    def receive(request: httpx.Request) -> httpx.Response:
        if is_hook(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200)
        return linear_provider()(request)

    await manage.test(
        services,
        actor,
        access,
        world.a.project_id,
        hook["_id"],
        httpx.AsyncClient(transport=httpx.MockTransport(receive)),
        resolve=public,
    )
    await _destination(services, world, "linear", team_id="team-1")
    await _ended_session(services, world)
    worker = _worker(services, receive)
    for _ in range(3):
        assert await worker.run_once()
    by_type = {e["type"]: e for e in seen}
    assert set(by_type) == {"ping", "session.completed", "ticket.created"}
    assert by_type["ticket.created"]["data"]["ticket"] == {
        "provider": "linear",
        "external_id": "ENG-1",
        "url": "https://linear.app/acme/issue/ENG-1",
    }
    shape = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$"
    import re

    assert all(re.match(shape, e["created_at"]) for e in seen), [e["created_at"] for e in seen]


async def test_a_destination_test_is_kept_on_its_card(services: Services, world: World) -> None:
    actor, access = await _admin(services, world)
    conn = await _connection(services, world, "linear")
    dest = await _destination(services, world, "linear", conn, team_id="team-1")
    refused = httpx.AsyncClient(transport=httpx.MockTransport(linear_provider(refuse=True)))
    result = await manage.test(services, actor, access, world.a.project_id, dest["_id"], refused)
    assert result["ok"] is False
    shown = (await manage.overview(services, access, world.a.project_id))["destinations"][0]
    assert shown["health"]["lastTest"]["ok"] is False and shown["health"]["lastTest"]["code"] == 401
    ok = httpx.AsyncClient(transport=httpx.MockTransport(linear_provider()))
    assert (await manage.test(services, actor, access, world.a.project_id, dest["_id"], ok))["ok"]
    shown = (await manage.overview(services, access, world.a.project_id))["destinations"][0]
    assert shown["health"]["lastTest"]["ok"] is True


async def test_destination_and_connection_views_never_carry_a_secret(
    services: Services, world: World
) -> None:
    _, access = await _admin(services, world)
    conn = await _connection(services, world, "linear")
    await _destination(services, world, "linear", conn, team_id="team-1")
    text = json.dumps(
        [
            await manage.overview(services, access, world.a.project_id),
            await connections.overview(services, access),
        ],
        default=str,
    )
    assert (
        "linear-secret-value" not in text and "secret_enc" not in text and "refresh_enc" not in text
    )


async def test_a_provider_that_says_when_to_try_again_is_believed_even_for_a_refusal(
    services: Services, world: World, clock: ManualClock
) -> None:
    """Linear and GitHub name a wait with `Retry-After`; a refusal that carries one is tried again then."""
    await _destination(services, world, "linear", team_id="team-1")
    await _destination(services, world, "github", repo="acme/shop", labels=[])
    await _ended_session(services, world)
    refuse = httpx.Response(422, headers={"Retry-After": "7"}, json={"errors": [{"message": "no"}]})
    worker = _worker(services, lambda _r: refuse)
    assert await worker.run_once() and await worker.run_once()
    for row in await _rows(world, "deliveries"):
        assert row["status"] == "pending" and row["next_attempt_at"] - clock.now() == timedelta(
            seconds=7
        )


async def test_an_org_over_the_cap_after_the_migration_sees_every_connection(
    services: Services, world: World
) -> None:
    """Migration 0007 can leave more than MAX_PER_ORG: all are listed, and no new one is added."""
    for _ in range(connections.MAX_PER_ORG + 5):
        await _connection(services, world, "linear")
    _actor, access = await _admin(services, world)
    listed = await connections.overview(services, access)
    assert len(listed["connections"]) == connections.MAX_PER_ORG + 5
    app = make_platform_app(services)
    app.state.ticket_http = httpx.AsyncClient(transport=httpx.MockTransport(linear_provider()))
    async with api_client(app) as client:
        refused = await client.post(
            f"/api/v1/orgs/{world.a.org_id}/connections/linear/api-key",
            json={"apiKey": LINEAR_KEY},
            headers=bearer(world.a.token),
        )
    assert_error(refused, 409, "too_many_connections")
