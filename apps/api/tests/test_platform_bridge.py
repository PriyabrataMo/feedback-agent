"""
The platform joined up: a key an organisation created in the dashboard is the key the widget uses, and
what the widget records is visible to that organisation's members and to nobody else.

The app is the real one (`create_app`), given the test database in place of the one its lifespan would
open. The data plane's session store is sqlite and blocks by design (app/sessions.py), hence the marker.
"""

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, api_client, assert_error, bearer, sdk_headers
from tenancy_kit import World, add_member

from app.main import create_app
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

ORIGIN = "https://app.example.com"


pytestmark = pytest.mark.blocking_data_plane


@pytest_asyncio.fixture
async def client(
    services: Services, realtime: ScriptedRealtime
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    async with api_client(app) as http:
        yield http


async def _project_with_key(client: httpx.AsyncClient, world: World) -> tuple[str, str]:
    created = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": "Checkout", "allowedOrigins": [ORIGIN]},
        headers=bearer(world.a.token),
    )
    assert created.status_code == 201, created.text
    return created.json()["id"], created.json()["keys"][0]["publicKey"]


async def test_a_dashboard_key_runs_the_widget_and_its_org_sees_the_session(
    client: httpx.AsyncClient, world: World
) -> None:
    project_id, key = await _project_with_key(client, world)
    preflight = await client.options("/api/v1/sessions", headers={"Origin": ORIGIN})
    assert preflight.headers["access-control-allow-origin"] == ORIGIN

    started = await client.post(
        "/api/v1/sessions",
        json={"url": "https://app.example.com/cart"},
        headers=sdk_headers(key, origin=ORIGIN),
    )
    assert started.status_code == 201, started.text
    used = await world.raw["project_keys"].find_one({"public_key": key})
    assert used is not None and used["last_used_at"] is not None
    session_id = started.json()["sessionId"]
    sdk = sdk_headers(key, origin=ORIGIN)
    await client.post(
        f"/api/v1/sessions/{session_id}/events",
        json={"seq": 0, "events": [{"type": 4}, {"type": 3}]},
        headers=sdk,
    )
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json={"transcript": [{"role": "user", "text": "The pay button does nothing", "at": 1}]},
        headers=sdk,
    )
    assert ended.status_code == 200

    org = f"/api/v1/orgs/{world.a.org_id}/sessions"
    viewer = await add_member(world.raw, world.a, "viewer")
    listed = await client.get(org, headers=bearer(viewer.token))
    mine = [s for s in listed.json()["sessions"] if s["id"] == session_id]
    assert len(mine) == 1 and mine[0]["projectId"] == project_id
    assert mine[0]["prefix"].startswith(f"{world.a.org_id}/{project_id}/")
    detail = await client.get(f"{org}/{session_id}", headers=bearer(viewer.token))
    assert detail.json()["replaySegments"] == 1 and detail.json()["status"] == "ended"
    events = await client.get(f"{org}/{session_id}/events", headers=bearer(viewer.token))
    assert events.json() == [{"type": 4}, {"type": 3}]
    by_project = await client.get(f"{org}?project={project_id}", headers=bearer(viewer.token))
    assert [s["id"] for s in by_project.json()["sessions"]] == [session_id]
    other = await client.get(f"{org}?project={world.a.project2_id}", headers=bearer(viewer.token))
    assert session_id not in [s["id"] for s in other.json()["sessions"]]

    # The other organisation: no list entry, no detail, no replay, no media, by any route.
    theirs = f"/api/v1/orgs/{world.b.org_id}/sessions"
    stranger = bearer(world.b.token)
    theirs_listed = (await client.get(theirs, headers=stranger)).json()["sessions"]
    assert theirs_listed and all(s["projectId"] != project_id for s in theirs_listed)
    for path in ("", "/events", "/media"):
        assert_error(
            await client.get(f"{theirs}/{session_id}{path}", headers=stranger), 404, "not_found"
        )
        assert_error(
            await client.get(f"{org}/{session_id}{path}", headers=stranger), 404, "not_found"
        )
    assert_error(
        await client.get(f"{org}?project={world.b.project_id}", headers=bearer(world.a.token)),
        422,
        "invalid_project",
    )
    assert_error(await client.get(org), 401, "unauthenticated")
    # Retrying a ticket is for admins, and only on their own organisation's sessions.
    retry = f"{org}/{session_id}/ticket/retry"
    assert_error(await client.post(retry, headers=bearer(viewer.token)), 403, "forbidden")
    assert_error(
        await client.post(f"{theirs}/{session_id}/ticket/retry", headers=stranger), 404, "not_found"
    )
    assert (await client.post(retry, headers=bearer(world.a.token))).status_code == 200


async def test_the_widget_is_refused_from_another_site_or_with_a_dead_key(
    client: httpx.AsyncClient, world: World
) -> None:
    project_id, key = await _project_with_key(client, world)
    elsewhere = await client.post(
        "/api/v1/sessions", json={}, headers=sdk_headers(key, origin="https://evil.example")
    )
    assert elsewhere.status_code == 403 and elsewhere.json() == {"error": "origin_not_allowed"}
    unknown = await client.options("/api/v1/sessions", headers={"Origin": "https://evil.example"})
    assert unknown.headers["access-control-allow-origin"] == ""
    missing = await client.post(
        "/api/v1/sessions", json={}, headers=sdk_headers("pk_live_" + "0" * 32, origin=ORIGIN)
    )
    assert missing.status_code == 401 and missing.json() == {"error": "invalid_key"}
    stranger = await client.post(
        "/api/v1/sessions", json={}, headers=sdk_headers(key + "x", origin="https://evil.example")
    )
    assert "access-control-allow-origin" not in stranger.headers


@pytest.mark.parametrize("what", ["key", "project", "org"])
async def test_a_revoked_key_a_suspended_project_and_a_suspended_org_stop_the_widget(
    services: Services, realtime: ScriptedRealtime, world: World, what: str
) -> None:
    # A fresh resolver per check, because answers are cached for a few seconds by design.
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    async with api_client(app) as client:
        project_id, key = await _project_with_key(client, world)
        if what == "key":
            await world.raw["project_keys"].update_one(
                {"public_key": key}, {"$set": {"status": "revoked"}}
            )
        elif what == "project":
            await world.raw["projects"].update_one(
                {"_id": project_id}, {"$set": {"status": "suspended"}}
            )
        else:
            await world.raw["orgs"].update_one(
                {"_id": world.a.org_id}, {"$set": {"status": "suspended"}}
            )
        refused = await client.post(
            "/api/v1/sessions", json={}, headers=sdk_headers(key, origin=ORIGIN)
        )
        assert refused.status_code == 401 and refused.json() == {"error": "invalid_key"}
        # The widget's own site can still read the refusal, so it can say reporting is off.
        assert refused.headers["access-control-allow-origin"] == ORIGIN
        preflight = await client.options("/api/v1/sessions", headers={"Origin": ORIGIN})
        assert preflight.headers["access-control-allow-origin"] == ORIGIN


async def test_a_site_some_project_allows_can_read_why_a_wrong_key_refused_it(
    client: httpx.AsyncClient, world: World
) -> None:
    """
    The site is another project's, so its preflight passes and the widget can read the 403 and say so. A site
    no project allows never gets that far from a browser, and is given nothing to read either way.
    """
    _, key = await _project_with_key(client, world)  # allows ORIGIN only
    known = world.a.origin  # another project's
    refused = await client.post("/api/v1/sessions", json={}, headers=sdk_headers(key, origin=known))
    assert refused.status_code == 403 and refused.json() == {"error": "origin_not_allowed"}
    assert refused.headers["access-control-allow-origin"] == known
    stranger = await client.post(
        "/api/v1/sessions", json={}, headers=sdk_headers(key, origin="https://nobody.example")
    )
    assert stranger.status_code == 403 and "access-control-allow-origin" not in stranger.headers
    anonymous = await client.post("/api/v1/sessions", json={}, headers={"X-Public-Key": key})
    assert anonymous.status_code == 403 and "access-control-allow-origin" not in anonymous.headers


async def test_the_resolver_remembers_an_answer_briefly(services: Services, world: World) -> None:
    now = [0.0]
    keys = SdkKeys(services.mongo, monotonic=lambda: now[0])
    assert (await keys.resolve(world.a.public_key)) is not None
    await world.raw["project_keys"].update_one(
        {"public_key": world.a.public_key}, {"$set": {"status": "revoked"}}
    )
    assert (await keys.resolve(world.a.public_key)) is not None
    now[0] = 31.0
    assert (await keys.resolve(world.a.public_key)) is None
    assert (await keys.resolve("not a key")) is None
    assert await keys.origin_known(world.a.origin) is True
    assert await keys.origin_known("https://nobody.example") is False


async def test_the_session_list_filters_by_status(client: httpx.AsyncClient, world: World) -> None:
    project_id, key = await _project_with_key(client, world)
    sdk = sdk_headers(key, origin=ORIGIN)
    ids: dict[str, str] = {}
    for name in ("recording", "ended", "abandoned", "cancelled"):
        started = await client.post(
            "/api/v1/sessions", json={"url": f"{ORIGIN}/{name}"}, headers=sdk
        )
        ids[name] = started.json()["sessionId"]
    assert (
        await client.post(f"/api/v1/sessions/{ids['ended']}/end", json={}, headers=sdk)
    ).is_success
    # Only a sweeper, or the widget cancelling, leaves these two; written as it would.
    for name in ("abandoned", "cancelled"):
        await world.raw["sessions"].update_one({"_id": ids[name]}, {"$set": {"status": name}})

    org = f"/api/v1/orgs/{world.a.org_id}/sessions"
    token = bearer(world.a.token)

    async def listed(status: str | None) -> set[str]:
        response = await client.get(org, params={"status": status} if status else {}, headers=token)
        return {s["id"] for s in response.json()["sessions"] if s["projectId"] == project_id}

    assert await listed(None) == set(ids.values())
    assert await listed("active") == {ids["recording"]}
    assert await listed("ended") == {ids["ended"]}
    # A cancelled session reads as abandoned, in the filter and in the row.
    assert await listed("abandoned") == {ids["abandoned"], ids["cancelled"]}
    rows = (await client.get(org, params={"status": "abandoned"}, headers=token)).json()["sessions"]
    assert {row["status"] for row in rows} == {"abandoned"}
    assert_error(await client.get(org, params={"status": "bogus"}, headers=token), 422, "invalid")
