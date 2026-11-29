"""
The edges of erasing a session (app/tenancy/deletion.py) that the main tests do not reach: two deletes racing,
a late purge that fails, a session whose storage prefix points outside its own project, and what the database
itself refuses so that such a row cannot exist.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import MemoryStorage, api_client, assert_error, bearer, make_platform_app
from pymongo.errors import WriteError
from tenancy_kit import World, session_doc

from app.db import TenancyViolation
from app.sessions import Session
from app.state import Services
from app.tenancy import deletion
from app.tenancy.dashboard_auth import Actor, org_access


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def _url(org_id: str, session_id: str) -> str:
    return f"/api/v1/orgs/{org_id}/sessions/{session_id}"


def _put(storage: MemoryStorage, prefix: str, *names: str) -> list[str]:
    keys = [f"{prefix}/{name}" for name in names]
    for key in keys:
        storage.objects[key] = (b"bytes", "application/octet-stream")
    return keys


async def test_when_another_delete_wins_the_race_this_one_is_not_found_and_records_nothing(
    client: httpx.AsyncClient,
    world: World,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The row is gone between this request's purge and its transaction: a 404, and no second audit event."""
    a = world.a
    target = a.session_ids[1]
    _put(storage, f"{a.org_id}/{a.project_id}/{target}", "media/000000.webm")
    real_delete_many = storage.delete_many

    async def the_other_request_lands(keys: list[str]) -> None:
        await real_delete_many(keys)
        await world.raw["sessions"].delete_one({"_id": target})

    monkeypatch.setattr(storage, "delete_many", the_other_request_lands)
    answer = await client.delete(_url(a.org_id, target), headers=bearer(a.token))
    assert_error(answer, 404, "not_found")
    assert await world.raw["audit_events"].count_documents({"action": "session.deleted"}) == 0


async def test_two_deletes_at_once_erase_once_and_audit_once(
    client: httpx.AsyncClient, world: World, storage: MemoryStorage
) -> None:
    a = world.a
    target = a.session_ids[2]
    keys = _put(storage, f"{a.org_id}/{a.project_id}/{target}", "media/000000.webm", "events/0")
    answers = await asyncio.gather(
        *(client.delete(_url(a.org_id, target), headers=bearer(a.token)) for _ in range(2))
    )
    assert sorted(answer.status_code for answer in answers) == [204, 404]
    assert not any(key in storage.objects for key in keys)
    assert await world.raw["sessions"].count_documents({"_id": target}) == 0
    assert await world.raw["audit_events"].count_documents({"action": "session.deleted"}) == 1


async def test_a_late_purge_that_fails_is_logged_and_hurts_nothing(
    client: httpx.AsyncClient,
    world: World,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    a = world.a
    active = a.session_ids[0]
    prefix = f"{a.org_id}/{a.project_id}/{active}"
    _put(storage, prefix, "media/000000.webm")
    calls = 0
    real_list = storage.list

    async def down_the_second_time(prefix_: str) -> list[str]:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError("storage is down")
        return await real_list(prefix_)

    monkeypatch.setattr(storage, "list", down_the_second_time)
    with caplog.at_level(logging.ERROR, logger="app.tenancy.deletion"):
        answer = await client.delete(_url(a.org_id, active), headers=bearer(a.token))
        assert answer.status_code == 204
        await asyncio.gather(*list(deletion._late))
    assert calls == 2
    assert any("could not remove late objects" in r.getMessage() for r in caplog.records)
    assert await world.raw["sessions"].count_documents({"_id": active}) == 0


async def test_a_late_purge_says_how_many_objects_it_found(
    client: httpx.AsyncClient,
    world: World,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    a = world.a
    active = a.session_ids[0]
    prefix = f"{a.org_id}/{a.project_id}/{active}"
    _put(storage, prefix, "media/000000.webm")
    real_sleep = deletion._sleep

    async def a_chunk_lands_meanwhile(seconds: float) -> None:
        _put(storage, prefix, "media/000001.webm", "media/000002.webm")
        await real_sleep(seconds)

    monkeypatch.setattr(deletion, "_sleep", a_chunk_lands_meanwhile)
    with caplog.at_level(logging.INFO, logger="app.tenancy.deletion"):
        answer = await client.delete(_url(a.org_id, active), headers=bearer(a.token))
        assert answer.status_code == 204
        await asyncio.gather(*list(deletion._late))
    assert not [key for key in storage.objects if key.startswith(f"{prefix}/")]
    assert any(
        "removed 2 objects stored after" in r.getMessage() and active in r.getMessage()
        for r in caplog.records
    )


async def test_a_session_whose_prefix_points_elsewhere_never_purges_anything(
    services: Services, world: World, storage: MemoryStorage
) -> None:
    """
    The database refuses such a row (next test), so this is the last wall: were one ever read, the delete
    stops at the storage boundary with a TenancyViolation, and the other tenant's objects stay.
    """
    a, b = world.a, world.b
    theirs = _put(storage, f"{b.org_id}/{b.project_id}/{b.session_ids[1]}", "media/000000.webm")
    mine = _put(storage, f"{a.org_id}/{a.project_id}/{a.session_ids[1]}", "media/000000.webm")
    actor = Actor(a.user_id, a.email, None, None, "")
    access = await org_access(services, actor, a.org_id, "admin")
    forged = Session(
        id=a.session_ids[1],
        project_id=a.project_id,
        prefix=f"{b.org_id}/{b.project_id}/{b.session_ids[1]}",
        status="ended",
        url="",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
        started_at="2040-01-15T12:00:00+00:00",
        ended_at="2040-01-15T12:01:00+00:00",
        transcript=[],
        context=None,
        usage=None,
    )
    with pytest.raises(TenancyViolation):
        await deletion.delete_session(services, actor, access, storage, forged)
    assert all(key in storage.objects for key in theirs + mine)
    assert await world.raw["sessions"].count_documents({"_id": a.session_ids[1]}) == 1
    assert await world.raw["audit_events"].count_documents({"action": "session.deleted"}) == 0


@pytest.mark.parametrize(
    "prefix",
    [
        "org_bravo/prj_bravo_1/ses_planted",  # another org's
        "org_alpha/prj_alpha_2/ses_planted",  # another project's
        "org_alpha/prj_alpha_1/ses_other",  # another session's
        "org_alpha/prj_alpha_1",  # the whole project
    ],
)
async def test_the_database_refuses_a_session_row_whose_prefix_is_not_its_own(
    world: World, prefix: str
) -> None:
    row: dict[str, Any] = session_doc("org_alpha", "prj_alpha_1", "ses_planted", prefix=prefix)
    with pytest.raises(WriteError):
        await world.raw["sessions"].insert_one(row)
    assert await world.raw["sessions"].count_documents({"_id": "ses_planted"}) == 0
