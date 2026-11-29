"""
Saved views: a name for a filter of the sessions list, one person's or shared with the organisation. Someone
else's personal view does not exist for you; a shared one is changed only by its owner, though an admin may stop
sharing it or delete it. Each person and each organisation holds a bounded number, a filter holds only what the
list accepts, and every change is in the audit log.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import NOW, World, add_member
from test_mcp import make_token

from app.state import Services
from app.tenancy import views as views_rules

URGENT = {"triage": "open", "priority": "urgent", "assignee": "me"}


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def url(world: World, tail: str = "", org: str | None = None) -> str:
    return f"/api/v1/orgs/{org or world.a.org_id}/views{tail}"


async def create(
    client: httpx.AsyncClient,
    world: World,
    token: str | None = None,
    *,
    org: str | None = None,
    headers: dict[str, str] | None = None,
    **body: Any,
) -> httpx.Response:
    sent = {"name": "Urgent", "filter": URGENT, **body}
    auth = {**bearer(token or world.a.token), **(headers or {})}
    return await client.post(url(world, org=org), json=sent, headers=auth)


async def made(
    client: httpx.AsyncClient, world: World, token: str | None = None, **body: Any
) -> str:
    answer = await create(client, world, token, **body)
    assert answer.status_code == 201, answer.text
    view_id: str = answer.json()["id"]
    return view_id


async def listed(
    client: httpx.AsyncClient, world: World, token: str | None = None
) -> list[dict[str, Any]]:
    answer = await client.get(url(world), headers=bearer(token or world.a.token))
    assert answer.status_code == 200, answer.text
    views: list[dict[str, Any]] = answer.json()["views"]
    return views


async def change(
    client: httpx.AsyncClient, world: World, view_id: str, body: Any, token: str | None = None
) -> httpx.Response:
    return await client.patch(
        url(world, f"/{view_id}"), json=body, headers=bearer(token or world.a.token)
    )


async def delete(
    client: httpx.AsyncClient, world: World, view_id: str, token: str | None = None
) -> httpx.Response:
    return await client.delete(url(world, f"/{view_id}"), headers=bearer(token or world.a.token))


async def audited(world: World, view_id: str) -> list[dict[str, Any]]:
    return (
        await world.raw["audit_events"]
        .find({"target.view_id": view_id})
        .sort("at", 1)
        .to_list(None)
    )


# --- making and listing -----------------------------------------------------------------------------


async def test_a_view_is_saved_personal_by_default_and_audited(
    client: httpx.AsyncClient, world: World
):
    answer = await create(client, world, name="  Urgent,   mine ")
    assert answer.status_code == 201
    view = answer.json()
    assert view["id"].startswith("viw_")
    assert view == {
        "id": view["id"],
        "name": "Urgent, mine",  # spaces are tidied
        "shared": False,
        "filter": URGENT,
        "ownerId": world.a.user_id,
        "ownerName": world.a.email,  # no name on the account: its email
        "mine": True,
        "createdAt": NOW.isoformat().replace("+00:00", "Z"),
        "updatedAt": NOW.isoformat().replace("+00:00", "Z"),
    }
    row = await world.raw["saved_views"].find_one({"_id": view["id"]})
    assert (
        row["org_id"] == world.a.org_id
        and row["owner_id"] == world.a.user_id
        and row["shared"] is False
    )
    (event,) = await audited(world, view["id"])
    assert event["action"] == "view.created" and event["meta"] == {
        "name": "Urgent, mine",
        "shared": False,
    }
    assert event["actor"] == {"type": "user", "id": world.a.user_id}


async def test_a_filter_is_cleaned_to_what_the_list_reads(client: httpx.AsyncClient, world: World):
    sent = {
        "q": "  checkout  ",
        "order": "desc",
        "status": None,
        "range": "7",
        "project": world.a.project_id,
    }
    view = (await create(client, world, filter=sent)).json()
    assert view["filter"] == {"project": world.a.project_id, "range": "7", "q": "checkout"}
    assert (await create(client, world, filter={"order": "asc", "q": "  "})).json()["filter"] == {
        "order": "asc"
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"colour": "red"},
        {"triage": "done"},
        {"status": "cancelled"},
        {"priority": "p1"},
        {"assignee": "not an id!"},
        {"range": "2"},
        {"range": 7},
        {"order": "up"},
        {"q": 5},
        {"q": "x" * 101},
        {"q": "a\nb"},
        {"project": "not valid!"},
        [],
        "triage=new",
        None,
    ],
)
async def test_a_filter_the_list_would_not_take_is_refused(
    client: httpx.AsyncClient, world: World, bad: Any
):
    assert_error(await create(client, world, filter=bad), 422, "invalid_view")
    assert await world.raw["saved_views"].count_documents({}) == 0


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"name": ""}, "invalid_view_name"),
        ({"name": "   "}, "invalid_view_name"),
        ({"name": "x" * 61}, "invalid_view_name"),
        ({"name": 7}, "invalid_view_name"),
        ({"shared": "yes"}, "invalid_view"),
        ({"colour": "red"}, "invalid_view"),
    ],
)
async def test_a_bad_name_or_field_is_refused(
    client: httpx.AsyncClient, world: World, body: dict[str, Any], code: str
):
    assert_error(await create(client, world, **body), 422, code)


async def test_the_list_is_my_views_then_the_shared_ones_each_by_name(
    client: httpx.AsyncClient, world: World
):
    member = await add_member(world.raw, world.a, "member")
    await made(client, world, member.token, name="zeta, theirs alone")
    await made(client, world, member.token, name="Beta", shared=True)
    await made(client, world, member.token, name="alpha", shared=True)
    await made(client, world, name="Mine too", shared=True)
    await made(client, world, name="apple")
    await made(client, world, name="Banana")
    names = [(v["name"], v["mine"], v["shared"]) for v in await listed(client, world)]
    assert names == [
        ("apple", True, False),
        ("Banana", True, False),
        ("Mine too", True, True),
        ("alpha", False, True),
        ("Beta", False, True),
    ]
    theirs = (await listed(client, world))[-1]
    assert theirs["ownerId"] == member.user_id and theirs["ownerName"] == member.email
    # Bravo sees none of it.
    other = await client.get(url(world, org=world.b.org_id), headers=bearer(world.b.token))
    assert other.status_code == 200 and other.json() == {"views": []}


async def test_a_retried_create_with_its_idempotency_key_saves_one_view(
    client: httpx.AsyncClient, world: World
):
    key = {"Idempotency-Key": "view-1"}
    first = await create(client, world, headers=key)
    again = await create(client, world, headers=key)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json() and again.headers["idempotent-replayed"] == "true"
    assert await world.raw["saved_views"].count_documents({}) == 1


# --- who may do what --------------------------------------------------------------------------------


async def test_someone_elses_personal_view_does_not_exist_for_me(
    client: httpx.AsyncClient, world: World
):
    member = await add_member(world.raw, world.a, "member")
    theirs = await made(client, world, member.token, name="Private")
    assert [
        v["name"] for v in await listed(client, world)
    ] == []  # not even for the owner of the org
    assert_error(await change(client, world, theirs, {"name": "Mine now"}), 404, "not_found")
    assert_error(await change(client, world, theirs, {"shared": False}), 404, "not_found")
    assert_error(await delete(client, world, theirs), 404, "not_found")
    for missing in ("viw_nope", "not valid!"):
        assert_error(await change(client, world, missing, {"name": "x"}), 404, "not_found")
        assert_error(await delete(client, world, missing), 404, "not_found")
    assert (await world.raw["saved_views"].find_one({"_id": theirs}))["name"] == "Private"


async def test_another_organisations_view_is_a_404(client: httpx.AsyncClient, world: World):
    theirs = await create(client, world, world.b.token, org=world.b.org_id, shared=True)
    assert theirs.status_code == 201
    view_id = theirs.json()["id"]
    assert_error(await change(client, world, view_id, {"shared": False}), 404, "not_found")
    assert_error(await delete(client, world, view_id), 404, "not_found")
    assert (await world.raw["saved_views"].find_one({"_id": view_id}))["shared"] is True


async def test_only_the_owner_changes_a_shared_view(client: httpx.AsyncClient, world: World):
    owner = await add_member(world.raw, world.a, "member", "owner_of_view")
    other = await add_member(world.raw, world.a, "member")
    view_id = await made(client, world, owner.token, name="Team", shared=True)
    for body in ({"name": "Mine"}, {"filter": {}}, {"shared": False}):
        assert_error(
            await change(client, world, view_id, body, other.token), 403, "view_owner_only"
        )
    assert_error(await delete(client, world, view_id, other.token), 403, "view_owner_only")
    renamed = await change(
        client, world, view_id, {"name": "Team triage", "filter": {"triage": "new"}}, owner.token
    )
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["filter"], renamed.json()["mine"]) == (
        "Team triage",
        {"triage": "new"},
        True,
    )
    updated = (await audited(world, view_id))[-1]
    assert updated["action"] == "view.updated" and updated["meta"]["changed"] == ["filter", "name"]


async def test_an_admin_may_stop_sharing_or_delete_a_shared_view_and_nothing_else(
    client: httpx.AsyncClient, world: World
):
    member = await add_member(world.raw, world.a, "member")
    admin = await add_member(world.raw, world.a, "admin")
    shared = await made(client, world, member.token, name="Noisy", shared=True)
    assert_error(
        await change(client, world, shared, {"name": "Quiet"}, admin.token), 403, "view_owner_only"
    )
    taken_back = await change(client, world, shared, {"shared": False}, admin.token)
    assert taken_back.status_code == 200
    assert (taken_back.json()["shared"], taken_back.json()["mine"]) == (False, False)
    # It is the owner's personal view again: gone from the admin's list, still in the owner's.
    assert [v["name"] for v in await listed(client, world, admin.token)] == []
    assert [(v["name"], v["shared"]) for v in await listed(client, world, member.token)] == [
        ("Noisy", False)
    ]
    event = (await audited(world, shared))[-1]
    assert event["action"] == "view.updated" and event["actor"]["id"] == admin.user_id
    assert event["meta"] == {"name": "Noisy", "shared": False, "changed": ["shared"]}
    # A shared one the admin deletes outright.
    other = await made(client, world, member.token, name="Old", shared=True)
    gone = await delete(client, world, other, admin.token)
    assert gone.status_code == 204 and gone.content == b""
    assert await world.raw["saved_views"].find_one({"_id": other}) is None
    event = (await audited(world, other))[-1]
    assert event["action"] == "view.deleted" and event["meta"] == {"name": "Old", "shared": True}


async def test_the_owner_changes_and_deletes_their_own_and_a_no_op_writes_nothing(
    client: httpx.AsyncClient, world: World
):
    view_id = await made(client, world)
    same = await change(
        client, world, view_id, {"name": "Urgent", "filter": URGENT, "shared": False}
    )
    assert same.status_code == 200 and same.json()["updatedAt"] == same.json()["createdAt"]
    assert [e["action"] for e in await audited(world, view_id)] == ["view.created"]
    shared = await change(client, world, view_id, {"shared": True})
    assert shared.status_code == 200 and shared.json()["shared"] is True
    assert_error(await change(client, world, view_id, {}), 422, "invalid_view")
    assert_error(
        await change(client, world, view_id, {"filter": {"triage": "done"}}), 422, "invalid_view"
    )
    assert_error(await change(client, world, view_id, {"name": ""}), 422, "invalid_view_name")
    assert (await delete(client, world, view_id)).status_code == 204
    assert [e["action"] for e in await audited(world, view_id)] == [
        "view.created",
        "view.updated",
        "view.deleted",
    ]
    assert_error(await delete(client, world, view_id), 404, "not_found")


async def test_a_viewer_reads_views_and_a_token_needs_sessions_write_to_save_one(
    client: httpx.AsyncClient, world: World
):
    await made(client, world, name="Team", shared=True)
    viewer = await add_member(world.raw, world.a, "viewer")
    assert [v["name"] for v in await listed(client, world, viewer.token)] == ["Team"]
    assert_error(await create(client, world, viewer.token), 403, "forbidden")
    reader, _ = await make_token(client, world, "sessions:read")
    assert [v["name"] for v in await listed(client, world, reader)] == ["Team"]
    assert_error(await create(client, world, reader), 403, "insufficient_scope")
    writer, token_id = await make_token(client, world, "sessions:write")
    view_id = await made(client, world, writer, name="By an agent")
    (event,) = await audited(world, view_id)
    assert event["via"] == {"type": "api_token", "id": token_id}


# --- limits and clean-up ----------------------------------------------------------------------------


async def test_each_person_and_the_organisation_hold_a_bounded_number(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(views_rules, "MAX_PERSONAL", 2)
    monkeypatch.setattr(views_rules, "MAX_SHARED", 2)
    member = await add_member(world.raw, world.a, "member")
    first = await made(client, world)
    await made(client, world)
    assert_error(await create(client, world), 409, "view_limit")
    await made(client, world, member.token)  # the limit is each person's own
    await made(client, world, name="Shared", shared=True)
    await made(client, world, member.token, name="Shared", shared=True)
    assert_error(await create(client, world, member.token, shared=True), 409, "view_limit")
    # Sharing a personal one needs room among the shared ones; taking one back needs room among my own.
    assert_error(await change(client, world, first, {"shared": True}), 409, "view_limit")
    shared = next(v["id"] for v in await listed(client, world) if v["shared"] and v["mine"])
    assert_error(await change(client, world, shared, {"shared": False}), 409, "view_limit")
    assert await world.raw["saved_views"].count_documents({"org_id": world.a.org_id}) == 5


async def test_a_member_who_leaves_takes_their_personal_views_and_leaves_the_shared_ones(
    client: httpx.AsyncClient, world: World
):
    member = await add_member(world.raw, world.a, "member")
    await made(client, world, member.token, name="Mine")
    await made(client, world, member.token, name="Team", shared=True)
    removed = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/members/{member.user_id}", headers=bearer(world.a.token)
    )
    assert removed.status_code == 204, removed.text
    left = await world.raw["saved_views"].find({"owner_id": member.user_id}).to_list(None)
    assert [(v["name"], v["shared"]) for v in left] == [("Team", True)]


async def test_purging_an_organisation_deletes_its_views(client: httpx.AsyncClient, world: World):
    await made(client, world)
    await made(client, world, name="Team", shared=True)
    theirs = await create(client, world, world.b.token, org=world.b.org_id)
    assert theirs.status_code == 201
    org = world.mongo.org(world.a.org)
    assert (await org.count_all())["saved_views"] == 2
    assert await org.mark_deleting()
    await org.purge_all()
    assert await world.raw["saved_views"].count_documents({"org_id": world.a.org_id}) == 0
    assert await world.raw["saved_views"].count_documents({"org_id": world.b.org_id}) == 1
