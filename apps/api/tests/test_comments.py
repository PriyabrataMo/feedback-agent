"""
Comments on a session (app/tenancy/comments.py, app/routes/comments.py): who may read, write, edit and delete them,
what a mention must be, that the people who are mentioned for the first time are told (and only them), and that a
comment never outlives its session.
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import MemoryStorage, api_client, assert_error, bearer, make_platform_app
from tenancy_kit import NOW, ManualClock, World, add_member

from app.state import Services
from app.tenancy import comments as comments_module
from app.tenancy import lifecycle
from app.tenancy.jobs import expire_job


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


class Told:
    """Stands in for `notifications.mention` and remembers who it was asked to tell."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self, services: Services, scope: Any, *, session: Any, comment: Any, author: Any, user_ids: Any
    ) -> None:
        self.calls.append(
            {
                "session": session.id,
                "project": scope.project_id,
                "comment": comment["_id"],
                "body": comment["body"],
                "author": author.user_id,
                "user_ids": list(user_ids),
            }
        )


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> Told:
    told = Told()
    monkeypatch.setattr(comments_module, "mention", told)
    return told


def comments_url(world: World, session_id: str | None = None) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/sessions/{session_id or world.a.session_ids[1]}/comments"


async def say(
    client: httpx.AsyncClient, token: str, world: World, body: Any = "Look here", **more: Any
) -> httpx.Response:
    return await client.post(
        comments_url(world), json={"body": body, **more}, headers=bearer(token)
    )


async def api_token(client: httpx.AsyncClient, world: World, *scopes: str) -> str:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": list(scopes)},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    return str(made.json()["token"])


# --- writing and reading ---------------------------------------------------------------------------


async def test_a_comment_is_pinned_to_a_moment_and_read_back_oldest_first(
    client: httpx.AsyncClient, world: World, clock: ManualClock
) -> None:
    owner = world.a
    await world.raw["users"].update_one({"_id": owner.user_id}, {"$set": {"name": "Olive Owner"}})
    first = await say(client, owner.token, world, "  First thing\r\nsecond line  ", atMs=42000)
    assert first.status_code == 201, first.text
    made = first.json()
    assert made["body"] == "First thing\nsecond line"  # trimmed, line breaks kept
    assert (made["atMs"], made["mentions"], made["editedAt"]) == (42000, [], None)
    assert made["author"] == {
        "userId": owner.user_id,
        "name": "Olive Owner",
        "email": owner.email,
        "pictureUrl": None,
    }
    assert (made["sessionId"], made["projectId"]) == (owner.session_ids[1], owner.project_id)

    clock.advance(seconds=5)
    second = (await say(client, owner.token, world, "About the whole report")).json()
    assert second["atMs"] is None
    listed = await client.get(comments_url(world), headers=bearer(owner.token))
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"
    assert [c["id"] for c in listed.json()["comments"]] == [made["id"], second["id"]]

    # Filed under the session's own project, by its author, in the data layer's own fields.
    row = await world.raw["comments"].find_one({"_id": made["id"]})
    assert (row["org_id"], row["project_id"], row["session_id"]) == (
        owner.org_id,
        owner.project_id,
        owner.session_ids[1],
    )
    assert (row["author_id"], row["at_ms"], row["created_at"]) == (owner.user_id, 42000, NOW)


async def test_comments_belong_to_their_own_session(client: httpx.AsyncClient, world: World) -> None:
    other = world.a.session_ids[2]
    await say(client, world.a.token, world, "here")
    await client.post(
        comments_url(world, other), json={"body": "there"}, headers=bearer(world.a.token)
    )
    here = await client.get(comments_url(world), headers=bearer(world.a.token))
    there = await client.get(comments_url(world, other), headers=bearer(world.a.token))
    assert [c["body"] for c in here.json()["comments"]] == ["here"]
    assert [c["body"] for c in there.json()["comments"]] == ["there"]


async def test_the_same_idempotency_key_makes_one_comment(
    client: httpx.AsyncClient, world: World
) -> None:
    headers = {**bearer(world.a.token), "Idempotency-Key": "once"}
    first = await client.post(comments_url(world), json={"body": "x"}, headers=headers)
    again = await client.post(comments_url(world), json={"body": "x"}, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.headers["idempotent-replayed"] == "true" and again.json() == first.json()
    assert await world.raw["comments"].count_documents({}) == 1


async def test_what_a_comment_may_say(client: httpx.AsyncClient, world: World) -> None:
    token = world.a.token
    for body in ("", "   \n ", "x" * 4001, 5, None):
        refused = await say(client, token, world, body)
        assert_error(
            refused,
            422,
            "invalid_comment",
            field="body",
            allowed={"minLength": 1, "maxLength": 4000},
        )
    for at in (-1, 3_600_001, 1.5, "42", True):
        assert_error(
            await say(client, token, world, atMs=at),
            422,
            "invalid_time",
            field="atMs",
            allowed={"min": 0, "max": 3_600_000},
        )
    assert (await say(client, token, world, "x" * 4000, atMs=0)).status_code == 201
    cleaned = await say(client, token, world, "a\x00b\x07c\td")  # control characters go, a tab stays
    assert cleaned.json()["body"] == "abc\td"
    assert await world.raw["comments"].count_documents({}) == 2


async def test_a_comment_needs_a_session_of_the_callers_org(
    client: httpx.AsyncClient, world: World
) -> None:
    token = bearer(world.a.token)
    theirs = world.b.session_ids[1]
    url = f"/api/v1/orgs/{world.a.org_id}/sessions/{theirs}/comments"
    assert_error(await client.get(url, headers=token), 404, "not_found")
    assert_error(await client.post(url, json={"body": "x"}, headers=token), 404, "not_found")
    missing = f"/api/v1/orgs/{world.a.org_id}/sessions/ses_nothing/comments"
    assert_error(await client.get(missing, headers=token), 404, "not_found")
    # Another org's own members cannot reach this org's session either.
    outsider = f"/api/v1/orgs/{world.a.org_id}/sessions/{world.a.session_ids[1]}/comments"
    assert_error(
        await client.get(outsider, headers=bearer(world.b.token)), 404, "not_found"
    )
    assert await world.raw["comments"].count_documents({}) == 0


# --- who may do what ---------------------------------------------------------------------------------


async def test_a_viewer_reads_but_a_member_writes(client: httpx.AsyncClient, world: World) -> None:
    viewer = await add_member(world.raw, world.a, "viewer")
    member = await add_member(world.raw, world.a, "member")
    assert (await say(client, member.token, world, "mine")).status_code == 201
    listed = await client.get(comments_url(world), headers=bearer(viewer.token))
    assert [c["body"] for c in listed.json()["comments"]] == ["mine"]
    assert_error(await say(client, viewer.token, world, "no"), 403, "forbidden")
    assert await world.raw["comments"].count_documents({}) == 1


async def test_an_api_token_needs_the_comment_scopes(
    client: httpx.AsyncClient, world: World
) -> None:
    reader = await api_token(client, world, "comments:read")
    writer = await api_token(client, world, "comments:write")  # write implies read
    sessions_only = await api_token(client, world, "sessions:read")
    assert (await client.get(comments_url(world), headers=bearer(reader))).status_code == 200
    assert_error(
        await say(client, reader, world),
        403,
        "insufficient_scope",
        requiredScope="comments:write",
    )
    assert (await say(client, writer, world, "from an agent")).status_code == 201
    assert (await client.get(comments_url(world), headers=bearer(writer))).status_code == 200
    assert_error(
        await client.get(comments_url(world), headers=bearer(sessions_only)),
        403,
        "insufficient_scope",
        requiredScope="comments:read",
    )
    listed = await client.get(comments_url(world), headers=bearer(reader))
    assert [c["body"] for c in listed.json()["comments"]] == ["from an agent"]


# --- mentions ------------------------------------------------------------------------------------------


async def test_a_mention_names_a_member_and_tells_them_once(
    client: httpx.AsyncClient, world: World, told: Told
) -> None:
    owner = world.a
    maya = await add_member(world.raw, owner, "member", "maya")
    sam = await add_member(world.raw, owner, "viewer", "sam")
    await world.raw["users"].update_one({"_id": maya.user_id}, {"$set": {"name": "Maya Mentioned"}})

    # Repeats collapse, the author is never told about their own mention, and nobody else is named.
    made = await say(
        client,
        owner.token,
        world,
        "@Maya please look at 0:42",
        atMs=42000,
        mentions=[maya.user_id, maya.user_id, owner.user_id],
    )
    assert made.status_code == 201, made.text
    assert made.json()["mentions"] == [
        {"userId": maya.user_id, "name": "Maya Mentioned", "email": maya.email},
        {"userId": owner.user_id, "name": None, "email": owner.email},
    ]
    assert told.calls == [
        {
            "session": owner.session_ids[1],
            "project": owner.project_id,
            "comment": made.json()["id"],
            "body": "@Maya please look at 0:42",
            "author": owner.user_id,
            "user_ids": [maya.user_id],
        }
    ]
    # No mention, no email.
    await say(client, owner.token, world, "nothing to tell")
    assert len(told.calls) == 1

    # Editing: only the person added by the edit is told, never one who was already mentioned.
    url = f"{comments_url(world)}/{made.json()['id']}"
    edited = await client.patch(
        url,
        json={"body": "@Maya @Sam please look", "mentions": [maya.user_id, sam.user_id]},
        headers=bearer(owner.token),
    )
    assert edited.status_code == 200, edited.text
    assert [m["userId"] for m in edited.json()["mentions"]] == [maya.user_id, sam.user_id]
    assert [call["user_ids"] for call in told.calls] == [[maya.user_id], [sam.user_id]]
    assert told.calls[1]["body"] == "@Maya @Sam please look"
    # A person who left the org stays on the comment, and is shown by their identity.
    await world.raw["memberships"].delete_one({"user_id": sam.user_id})
    listed = await client.get(comments_url(world), headers=bearer(owner.token))
    assert [m["userId"] for m in listed.json()["comments"][0]["mentions"]] == [
        maya.user_id,
        sam.user_id,
    ]


async def test_only_members_of_this_org_can_be_mentioned(
    client: httpx.AsyncClient, world: World, told: Told
) -> None:
    stranger = world.b.user_id
    expected = {"field": "mentions", "allowed": {"maxItems": 20}}
    for mentions in (
        [stranger],
        ["usr_nobody"],
        [world.a.user_id, stranger],
        "usr_a",
        [5],
        [{"userId": world.a.user_id}],
        ["../x"],
        [f"usr_{i}" for i in range(21)],
    ):
        assert_error(
            await say(client, world.a.token, world, mentions=mentions),
            422,
            "invalid_mentions",
            **expected,
        )
    assert await world.raw["comments"].count_documents({}) == 0 and told.calls == []
    assert (await say(client, world.a.token, world, mentions=[])).status_code == 201
    assert (await say(client, world.a.token, world, mentions=None)).status_code == 201


async def test_a_notification_that_fails_does_not_undo_the_comment(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the mail outbox is down")

    monkeypatch.setattr(comments_module, "mention", broken)
    maya = await add_member(world.raw, world.a, "member", "maya")
    made = await say(client, world.a.token, world, mentions=[maya.user_id])
    assert made.status_code == 201
    assert await world.raw["comments"].count_documents({"_id": made.json()["id"]}) == 1


# --- editing and deleting ------------------------------------------------------------------------


async def test_only_the_author_edits_a_comment(
    client: httpx.AsyncClient, world: World, clock: ManualClock
) -> None:
    owner, admin = world.a, await add_member(world.raw, world.a, "admin")
    made = (await say(client, owner.token, world, "first words")).json()
    url = f"{comments_url(world)}/{made['id']}"

    for token in (admin.token, await api_token(client, world, "comments:write")):
        # an admin, and a token acting for the owner: neither is the author in the case of the admin
        pass
    assert_error(
        await client.patch(url, json={"body": "mine now"}, headers=bearer(admin.token)),
        403,
        "forbidden",
    )
    assert (await world.raw["comments"].find_one({"_id": made["id"]}))["body"] == "first words"

    # An edit that changes nothing is not an edit.
    same = await client.patch(url, json={"body": "first words"}, headers=bearer(owner.token))
    assert same.status_code == 200 and same.json()["editedAt"] is None
    clock.advance(minutes=1)
    done = await client.patch(url, json={"body": "better words"}, headers=bearer(owner.token))
    assert done.status_code == 200, done.text
    assert done.json()["body"] == "better words" and done.json()["atMs"] is None
    assert done.json()["editedAt"] == "2040-01-15T12:01:00Z"
    stored = await world.raw["comments"].find_one({"_id": made["id"]})
    assert (stored["body"], stored["edited_at"]) == ("better words", NOW + timedelta(minutes=1))

    for patch in ({}, {"atMs": 5}, {"body": ""}, {"body": 3}, {"mentions": "x"}):
        refused = await client.patch(url, json=patch, headers=bearer(owner.token))
        assert refused.status_code == 422, patch
    gone = f"{comments_url(world)}/cmt_0000000000000000"
    assert_error(
        await client.patch(gone, json={"body": "x"}, headers=bearer(owner.token)), 404, "not_found"
    )


async def test_the_author_or_a_signed_in_admin_deletes_a_comment(
    client: httpx.AsyncClient, world: World
) -> None:
    owner = world.a
    member = await add_member(world.raw, owner, "member")
    other = await add_member(world.raw, owner, "member", "other")
    admin = await add_member(world.raw, owner, "admin")
    mine = (await say(client, member.token, world, "mine")).json()["id"]
    theirs = (await say(client, other.token, world, "theirs")).json()["id"]
    base = comments_url(world)

    # Not someone else's, whatever a member thinks of it.
    assert_error(await client.delete(f"{base}/{theirs}", headers=bearer(member.token)), 403, "forbidden")
    # An admin's token acts as the admin but never deletes what someone else wrote ...
    admin_token = await api_token_for(client, world, admin.token, "comments:write")
    assert_error(await client.delete(f"{base}/{theirs}", headers=bearer(admin_token)), 403, "forbidden")
    assert await world.raw["comments"].count_documents({}) == 2

    deleted = await client.delete(f"{base}/{mine}", headers=bearer(member.token))
    assert deleted.status_code == 204 and deleted.content == b""
    assert_error(await client.delete(f"{base}/{mine}", headers=bearer(member.token)), 404, "not_found")
    # ... but a signed-in admin does, and so does an owner.
    assert (await client.delete(f"{base}/{theirs}", headers=bearer(admin.token))).status_code == 204
    own = (await say(client, admin.token, world, "an admin's own")).json()["id"]
    via_token = await client.delete(f"{base}/{own}", headers=bearer(admin_token))
    assert via_token.status_code == 204  # the token acts for its author
    again = (await say(client, member.token, world, "owner will remove")).json()["id"]
    assert (await client.delete(f"{base}/{again}", headers=bearer(owner.token))).status_code == 204
    assert await world.raw["comments"].count_documents({}) == 0


async def api_token_for(
    client: httpx.AsyncClient, world: World, token: str, *scopes: str
) -> str:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": list(scopes)},
        headers=bearer(token),
    )
    assert made.status_code == 201, made.text
    return str(made.json()["token"])


async def test_a_comment_id_only_works_under_its_own_session(
    client: httpx.AsyncClient, world: World
) -> None:
    made = (await say(client, world.a.token, world, "here")).json()
    wrong = f"{comments_url(world, world.a.session_ids[2])}/{made['id']}"
    token = bearer(world.a.token)
    assert_error(await client.patch(wrong, json={"body": "x"}, headers=token), 404, "not_found")
    assert_error(await client.delete(wrong, headers=token), 404, "not_found")
    other_org = f"/api/v1/orgs/{world.b.org_id}/sessions/{world.b.session_ids[1]}/comments/{made['id']}"
    assert_error(
        await client.delete(other_org, headers=bearer(world.b.token)), 404, "not_found"
    )
    assert await world.raw["comments"].count_documents({"_id": made["id"]}) == 1


# --- a comment never outlives its session ------------------------------------------------------------


async def test_deleting_a_session_deletes_its_comments_and_no_others(
    client: httpx.AsyncClient, world: World
) -> None:
    gone, kept = world.a.session_ids[1], world.a.session_ids[2]
    await say(client, world.a.token, world, "doomed")
    await client.post(comments_url(world, kept), json={"body": "kept"}, headers=bearer(world.a.token))
    answer = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/sessions/{gone}", headers=bearer(world.a.token)
    )
    assert answer.status_code == 204, answer.text
    left = await world.raw["comments"].find({}).to_list(None)
    assert [(row["session_id"], row["body"]) for row in left] == [(kept, "kept")]


async def test_retention_erases_the_comments_of_the_sessions_it_expires(
    services: Services, client: httpx.AsyncClient, world: World, storage: MemoryStorage
) -> None:
    old, young = world.a.session_ids[1], world.a.session_ids[2]
    await say(client, world.a.token, world, "old words")
    await client.post(comments_url(world, young), json={"body": "young"}, headers=bearer(world.a.token))
    await world.raw["sessions"].update_one(
        {"_id": old}, {"$set": {"started_at": NOW - timedelta(days=400)}}
    )
    doc = {**expire_job(world.a.org_id, NOW), "org_id": world.a.org_id}
    assert await lifecycle.expire(services, doc) is True
    assert await world.raw["sessions"].count_documents({"_id": old}) == 0
    left = await world.raw["comments"].find({}).to_list(None)
    assert [row["body"] for row in left] == ["young"]


async def test_purging_an_org_or_a_project_removes_its_comments(
    client: httpx.AsyncClient, world: World
) -> None:
    await say(client, world.a.token, world, "in project one")
    await client.post(
        comments_url(world, world.a.session2_id),
        json={"body": "in project two"},
        headers=bearer(world.a.token),
    )
    await say_in_b(client, world, "someone else's")
    org = world.mongo.org(world.a.org)
    assert (await org.count_all())["comments"] == 2
    assert await org.mark_deleting() is True
    assert (await org.purge_all())["comments"] == 2
    left = await world.raw["comments"].find({}).to_list(None)
    assert [row["body"] for row in left] == ["someone else's"]


async def say_in_b(client: httpx.AsyncClient, world: World, body: str) -> None:
    url = f"/api/v1/orgs/{world.b.org_id}/sessions/{world.b.session_ids[1]}/comments"
    made = await client.post(url, json={"body": body}, headers=bearer(world.b.token))
    assert made.status_code == 201, made.text
