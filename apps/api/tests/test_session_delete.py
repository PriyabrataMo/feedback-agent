"""
DELETE /orgs/{org}/sessions/{id}: erase one recorded session (app/tenancy/deletion.py).

The session's objects go first and its rows, delivery log and an audit event go in one transaction after, so a
failure at either step leaves something the same request can finish. Only a signed-in admin or owner may do it,
never an API token, and another organisation's session is the same 404 as one that does not exist.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import (
    PROVIDER_LEAK,
    MemoryStorage,
    api_client,
    assert_error,
    bearer,
    make_platform_app,
)
from tenancy_kit import NOW, World, add_member

from app.db import Unavailable
from app.integrations.queue import new_delivery
from app.state import Services
from app.tenancy import scopes
from app.tenancy.scope import ProjectScope

SECRET = "words only the transcript and the summary hold"


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def url(org_id: str, session_id: str) -> str:
    return f"/api/v1/orgs/{org_id}/sessions/{session_id}"


def put_objects(storage: MemoryStorage, org_id: str, project_id: str, session_id: str) -> list[str]:
    keys = [
        f"{org_id}/{project_id}/{session_id}/{part}"
        for part in ("media/000000.webm", "media/000001.webm", "events/000000.ndjson")
    ]
    for key in keys:
        storage.objects[key] = (b"bytes", "application/octet-stream")
    return keys


async def put_delivery(services: Services, org_id: str, project_id: str, session_id: str) -> str:
    destination = {"_id": f"dst_{session_id}", "kind": "webhook"}
    delivery = new_delivery(destination, session_id, "session.completed", NOW)
    await (
        services.mongo.project(ProjectScope(org_id, project_id))
        .coll("deliveries")
        .insert_one(delivery)
    )
    return str(delivery["_id"])


class Seeded:
    """The session to delete, and neighbours that must come through untouched."""

    def __init__(self, world: World, services: Services, storage: MemoryStorage) -> None:
        self.world, self.services, self.storage = world, services, storage
        self.target = world.a.session_ids[1]  # ended
        self.mine: list[str] = []
        self.kept: list[str] = []

    async def fill(self) -> "Seeded":
        a, b = self.world.a, self.world.b
        self.mine = put_objects(self.storage, a.org_id, a.project_id, self.target)
        for org_id, project_id, session_id in (
            (a.org_id, a.project_id, a.session_ids[0]),  # the project's other session
            (a.org_id, a.project_id, f"{self.target}0"),  # an id that starts like the target's
            (a.org_id, a.project2_id, a.session2_id),  # another project's session
            (b.org_id, b.project_id, b.session_ids[1]),  # another organisation's
        ):
            self.kept += put_objects(self.storage, org_id, project_id, session_id)
        await self.world.raw["sessions"].update_one(
            {"_id": self.target},
            {
                "$set": {
                    "transcript": [{"role": "user", "text": SECRET, "at": 1}],
                    "summary": SECRET,
                }
            },
        )
        self.mine_delivery = await put_delivery(self.services, a.org_id, a.project_id, self.target)
        self.kept_delivery = await put_delivery(
            self.services, a.org_id, a.project_id, a.session_ids[2]
        )
        return self

    async def untouched(self) -> bool:
        """Nothing of the target's is gone, and nothing was written about it."""
        raw = self.world.raw
        return (
            all(key in self.storage.objects for key in self.mine)
            and await raw["sessions"].count_documents({"_id": self.target}) == 1
            and await raw["deliveries"].count_documents({"_id": self.mine_delivery}) == 1
            and await raw["audit_events"].count_documents({"action": "session.deleted"}) == 0
        )


@pytest_asyncio.fixture
async def seeded(world: World, services: Services, storage: MemoryStorage) -> Seeded:
    return await Seeded(world, services, storage).fill()


async def test_an_owner_deletes_the_session_and_everything_it_holds(
    client: httpx.AsyncClient, seeded: Seeded
) -> None:
    world, storage = seeded.world, seeded.storage
    sessions_before = await world.raw["sessions"].count_documents({})

    answer = await client.delete(url(world.a.org_id, seeded.target), headers=bearer(world.a.token))
    assert answer.status_code == 204 and answer.content == b""
    assert answer.headers["cache-control"] == "no-store"

    assert not any(key in storage.objects for key in seeded.mine)
    assert set(seeded.kept) <= set(
        storage.objects
    )  # the neighbours' recordings are all still there
    assert await world.raw["sessions"].count_documents({}) == sessions_before - 1
    assert await world.raw["sessions"].count_documents({"_id": seeded.target}) == 0
    assert await world.raw["deliveries"].count_documents({"_id": seeded.mine_delivery}) == 0
    assert await world.raw["deliveries"].count_documents({"_id": seeded.kept_delivery}) == 1
    mine = url(world.a.org_id, seeded.target)
    for path in ("", "/events", "/media"):
        read = await client.get(mine + path, headers=bearer(world.a.token))
        assert_error(read, 404, "not_found")
    listed = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/sessions", headers=bearer(world.a.token)
    )
    assert seeded.target not in [s["id"] for s in listed.json()["sessions"]]
    # Deleting it again is the same answer as deleting something that was never there.
    again = await client.delete(mine, headers=bearer(world.a.token))
    assert_error(again, 404, "not_found")
    assert await world.raw["audit_events"].count_documents({"action": "session.deleted"}) == 1


async def test_the_audit_event_says_who_what_and_how_much_and_never_the_recording(
    client: httpx.AsyncClient, seeded: Seeded
) -> None:
    world = seeded.world
    admin = await add_member(world.raw, world.a, "admin")
    deleted = await client.delete(url(world.a.org_id, seeded.target), headers=bearer(admin.token))
    assert deleted.status_code == 204

    [event] = await world.raw["audit_events"].find({"action": "session.deleted"}).to_list(None)
    assert (event["org_id"], event["project_id"]) == (world.a.org_id, world.a.project_id)
    assert event["actor"] == {"type": "user", "id": admin.user_id} and "via" not in event
    assert event["target"] == {"session_id": seeded.target}
    assert event["meta"] == {"status": "ended", "objects": 3}
    assert event["at"] == NOW
    assert SECRET not in json.dumps(event, default=str)

    listed = await client.get(f"/api/v1/orgs/{world.a.org_id}/audit", headers=bearer(world.a.token))
    [shown] = [e for e in listed.json()["events"] if e["action"] == "session.deleted"]
    assert shown["projectId"] == world.a.project_id and shown["actor"]["id"] == admin.user_id


async def test_an_active_session_can_be_deleted_too(
    client: httpx.AsyncClient, seeded: Seeded
) -> None:
    """Abandoned sessions stay `active` for ever today, so refusing would make them undeletable."""
    world = seeded.world
    active = world.a.session_ids[0]
    assert (await world.raw["sessions"].find_one({"_id": active}))["status"] == "active"
    answer = await client.delete(url(world.a.org_id, active), headers=bearer(world.a.token))
    assert answer.status_code == 204
    [event] = await world.raw["audit_events"].find({"action": "session.deleted"}).to_list(None)
    assert event["meta"]["status"] == "active"


@pytest.mark.parametrize("role", ["member", "viewer"])
async def test_only_an_admin_or_owner_may_delete(
    client: httpx.AsyncClient, seeded: Seeded, role: str
) -> None:
    world = seeded.world
    someone = await add_member(world.raw, world.a, role)
    refused = await client.delete(url(world.a.org_id, seeded.target), headers=bearer(someone.token))
    assert_error(refused, 403, "forbidden")
    assert await seeded.untouched()


async def test_no_api_token_may_delete_a_session(client: httpx.AsyncClient, seeded: Seeded) -> None:
    world = seeded.world
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "everything", "scopes": sorted(scopes.SCOPES)},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    refused = await client.delete(
        url(world.a.org_id, seeded.target), headers=bearer(made.json()["token"])
    )
    assert_error(refused, 403, "session_required")
    assert await seeded.untouched()


async def test_another_organisations_session_is_not_found_from_either_side(
    client: httpx.AsyncClient, seeded: Seeded
) -> None:
    world = seeded.world
    theirs = world.b.session_ids[1]
    # Alpha's owner, naming bravo's session in alpha's org, or bravo's org outright.
    for org_id, session_id, token in (
        (world.a.org_id, theirs, world.a.token),
        (world.b.org_id, theirs, world.a.token),
        (world.b.org_id, seeded.target, world.b.token),
    ):
        assert_error(
            await client.delete(url(org_id, session_id), headers=bearer(token)), 404, "not_found"
        )
    assert await seeded.untouched()
    assert await world.raw["sessions"].count_documents({"_id": theirs}) == 1
    assert set(seeded.kept) <= set(seeded.storage.objects)


@pytest.mark.parametrize(
    "session_id", ["ses_never_was", "not an id", "ses_alpha_1%2F..%2Fses_alpha_0"]
)
async def test_an_unknown_or_malformed_id_is_not_found_and_deletes_nothing(
    client: httpx.AsyncClient, seeded: Seeded, session_id: str
) -> None:
    world = seeded.world
    answer = await client.delete(url(world.a.org_id, session_id), headers=bearer(world.a.token))
    assert_error(answer, 404, "not_found")
    assert await seeded.untouched()
    assert set(seeded.kept) <= set(seeded.storage.objects)


async def test_a_caller_without_credentials_is_refused(
    client: httpx.AsyncClient, seeded: Seeded
) -> None:
    assert_error(
        await client.delete(url(seeded.world.a.org_id, seeded.target)), 401, "unauthenticated"
    )
    assert await seeded.untouched()


# --- a failure half way leaves something the same request can finish ------------------------------


async def test_when_storage_fails_nothing_else_changes_and_a_retry_finishes_the_job(
    client: httpx.AsyncClient, seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, storage = seeded.world, seeded.storage
    real_delete = storage.delete
    deleted = 0

    async def fails_after_one(key: str) -> None:
        nonlocal deleted
        if deleted:
            raise RuntimeError(f"S3 is down ({PROVIDER_LEAK})")
        deleted += 1
        await real_delete(key)  # the first object really goes

    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete", fails_after_one)
        refused = await client.delete(
            url(world.a.org_id, seeded.target), headers=bearer(world.a.token)
        )
    assert_error(refused, 502, "storage_unavailable")
    assert PROVIDER_LEAK not in refused.text  # what S3 said stays in the log
    assert await world.raw["sessions"].count_documents({"_id": seeded.target}) == 1
    assert await world.raw["deliveries"].count_documents({"_id": seeded.mine_delivery}) == 1
    assert await world.raw["audit_events"].count_documents({"action": "session.deleted"}) == 0
    assert 0 < sum(key in storage.objects for key in seeded.mine) < len(seeded.mine)  # half done

    retried = await client.delete(url(world.a.org_id, seeded.target), headers=bearer(world.a.token))
    assert retried.status_code == 204
    assert not any(key in storage.objects for key in seeded.mine)
    assert await world.raw["sessions"].count_documents({"_id": seeded.target}) == 0
    [event] = await world.raw["audit_events"].find({"action": "session.deleted"}).to_list(None)
    assert event["meta"]["objects"] == 2  # what the retry still found to remove


async def test_when_the_database_fails_after_storage_a_retry_finds_nothing_left_and_finishes(
    client: httpx.AsyncClient, seeded: Seeded, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, storage = seeded.world, seeded.storage
    real: Any = services.mongo.transaction

    async def down(fn: Any) -> Any:
        raise Unavailable()

    with monkeypatch.context() as patch:
        patch.setattr(services.mongo, "transaction", down)
        refused = await client.delete(
            url(world.a.org_id, seeded.target), headers=bearer(world.a.token)
        )
    assert_error(refused, 503, "unavailable")
    assert not any(key in storage.objects for key in seeded.mine)  # storage went first
    assert await world.raw["sessions"].count_documents({"_id": seeded.target}) == 1
    assert await world.raw["deliveries"].count_documents({"_id": seeded.mine_delivery}) == 1
    assert await world.raw["audit_events"].count_documents({"action": "session.deleted"}) == 0

    assert services.mongo.transaction == real
    retried = await client.delete(url(world.a.org_id, seeded.target), headers=bearer(world.a.token))
    assert retried.status_code == 204
    assert await world.raw["sessions"].count_documents({"_id": seeded.target}) == 0
    [event] = await world.raw["audit_events"].find({"action": "session.deleted"}).to_list(None)
    assert event["meta"]["objects"] == 0


# --- a session still recording ---------------------------------------------------------------------


async def test_a_live_session_stops_recording_first_and_its_late_chunks_are_purged_after_the_url_lifetime(
    client: httpx.AsyncClient, seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.tenancy import deletion

    world, storage = seeded.world, seeded.storage
    active = world.a.session_ids[0]
    prefix = f"{world.a.org_id}/{world.a.project_id}/{active}"
    storage.objects[f"{prefix}/media/000000.webm"] = (b"bytes", "video/webm")
    seen_status: list[str] = []
    real_delete_many = storage.delete_many

    async def delete_many(keys: list[str]) -> None:
        row = await world.raw["sessions"].find_one({"_id": active})
        seen_status.append(row["status"] if row else "gone")
        await real_delete_many(keys)

    monkeypatch.setattr(storage, "delete_many", delete_many)
    waits: list[float] = []
    the_window_passes = asyncio.Event()

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        await the_window_passes.wait()

    monkeypatch.setattr(deletion, "_sleep", sleep)

    answer = await client.delete(url(world.a.org_id, active), headers=bearer(world.a.token))
    assert answer.status_code == 204
    # It no longer took uploads or events while its objects were removed.
    assert seen_status[0] == "cancelled"
    assert not [k for k in storage.objects if k.startswith(f"{prefix}/")]

    # A chunk PUT through a URL signed before the delete lands now: the late purge finds it.
    storage.objects[f"{prefix}/media/000001.webm"] = (b"late", "video/webm")
    await asyncio.sleep(0)
    assert waits == [deletion.LATE_PURGE_SECONDS] and deletion.LATE_PURGE_SECONDS >= 300
    the_window_passes.set()
    await asyncio.gather(*list(deletion._late))
    assert not [k for k in storage.objects if k.startswith(f"{prefix}/")]
    assert {k for k in seeded.kept if not k.startswith(f"{prefix}/")} <= set(storage.objects)


async def test_an_ended_session_is_purged_once(
    client: httpx.AsyncClient, seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.tenancy import deletion

    async def sleep(_seconds: float) -> None:
        pytest.fail("nothing can upload to an ended session")

    monkeypatch.setattr(deletion, "_sleep", sleep)
    world = seeded.world
    before = set(deletion._late)
    answer = await client.delete(url(world.a.org_id, seeded.target), headers=bearer(world.a.token))
    assert answer.status_code == 204 and deletion._late <= before
