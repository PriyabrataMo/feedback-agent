"""
The edges of signing in (app/tenancy/accounts.py) that test_dashboard_api.py does not reach. A disabled account
is refused by every way in and is given no token. A returning Google user's new name and picture are kept, and a
Google answer without them erases nothing. First sign-ins that race make one account. A Google sign-in whose
token or nonce is not text is refused before Google is asked. /me leaves out an org that is being deleted.
"""

import asyncio
import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_app
from tenancy_kit import World, membership_doc
from test_dashboard_api import FakeGoogle

from app.routes import dashboard
from app.state import Services
from app.tenancy import accounts, passwords
from app.tenancy.google import GoogleIdentity

GOOGLE = "/api/v1/auth/google"


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest_asyncio.fixture
async def client(services: Services, google: FakeGoogle) -> AsyncIterator[httpx.AsyncClient]:
    app = make_app(dataclasses.replace(services, google=google), dashboard.router)
    async with api_client(app) as http:
        yield http


def _google_body(google: FakeGoogle, who: GoogleIdentity) -> dict[str, str]:
    """A sign-in body the fake Google vouches for, `who` with any name and picture."""
    token = f"google-token-{len(google.tokens)}"
    google.tokens[token] = ("n-1", who)
    return {"id_token": token, "nonce": "n-1"}


async def _row(world: World, user_id: str) -> dict[str, Any]:
    row = await world.raw["users"].find_one({"_id": user_id})
    assert row is not None
    return row


@pytest.mark.parametrize("way", ["Google, linked", "Google, by address", "dev"])
async def test_a_disabled_account_is_refused_by_every_way_in_and_given_no_token(
    client: httpx.AsyncClient, google: FakeGoogle, world: World, way: str
) -> None:
    user_id = world.a.user_id
    if way == "Google, linked":
        await world.raw["users"].update_one({"_id": user_id}, {"$set": {"google_sub": "g-a"}})
    await world.raw["users"].update_one({"_id": user_id}, {"$set": {"status": "disabled"}})
    before = await _row(world, user_id)
    tokens = await world.raw["auth_tokens"].count_documents({"user_id": user_id})

    if way == "dev":
        answer = await client.post("/api/v1/auth/dev", json={"email": world.a.email})
    else:
        sub = "g-a" if way == "Google, linked" else "g-new"
        answer = await client.post(
            GOOGLE, json=_google_body(google, GoogleIdentity(sub, world.a.email))
        )

    assert_error(answer, 403, "account_disabled")
    assert await world.raw["auth_tokens"].count_documents({"user_id": user_id}) == tokens
    assert (await _row(world, user_id)).get("last_login_at") == before.get("last_login_at")


async def test_a_disabled_demo_account_is_refused(
    services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(accounts, "_demo_failures", [])
    settings = dataclasses.replace(
        services.settings,
        environment="preprod",
        demo_login_email="demo@example.com",
        demo_login_password_hash=passwords._hash_sync("correct horse battery"),
    )
    good = {"email": "demo@example.com", "password": "correct horse battery"}
    app = make_app(dataclasses.replace(services, settings=settings), dashboard.router)
    async with api_client(app) as http:
        first = await http.post("/api/v1/auth/demo", json=good)
        assert first.status_code == 200, first.text
        demo = first.json()["user"]["id"]
        await world.raw["users"].update_one({"_id": demo}, {"$set": {"status": "disabled"}})
        assert_error(await http.post("/api/v1/auth/demo", json=good), 403, "account_disabled")
    assert accounts._demo_failures == []  # a refused account is not a wrong password


async def test_a_returning_google_user_keeps_their_newest_name_and_picture(
    client: httpx.AsyncClient, google: FakeGoogle, world: World
) -> None:
    old = "https://lh3.googleusercontent.com/a/kim-1"
    new = "https://lh3.googleusercontent.com/a/kim-2"
    first = await client.post(
        GOOGLE, json=_google_body(google, GoogleIdentity("g-kim", "kim@example.com", "Kim", old))
    )
    user = first.json()["user"]
    assert (user["name"], user["pictureUrl"]) == ("Kim", old)

    renamed = await client.post(
        GOOGLE,
        json=_google_body(google, GoogleIdentity("g-kim", "kim@example.com", "Kim Lee", new)),
    )
    assert (renamed.json()["user"]["name"], renamed.json()["user"]["pictureUrl"]) == (
        "Kim Lee",
        new,
    )

    # Google can leave both out (a profile made private): what we have stays.
    bare = await client.post(
        GOOGLE, json=_google_body(google, GoogleIdentity("g-kim", "kim@example.com"))
    )
    me = await client.get("/api/v1/me", headers=bearer(bare.json()["token"]))
    assert me.json()["user"] == {**user, "name": "Kim Lee", "pictureUrl": new}
    row = await _row(world, user["id"])
    assert (row["name"], row["picture_url"]) == ("Kim Lee", new)


@pytest.mark.parametrize("way", ["Google", "dev"])
async def test_first_sign_ins_that_race_make_one_account(
    client: httpx.AsyncClient, google: FakeGoogle, world: World, way: str
) -> None:
    if way == "dev":
        sends = [
            client.post("/api/v1/auth/dev", json={"email": "Sam@Example.com"}) for _ in range(6)
        ]
    else:
        who = GoogleIdentity("g-sam", "Sam@Example.com", "Sam")
        sends = [client.post(GOOGLE, json=_google_body(google, who)) for _ in range(6)]
    answers = await asyncio.gather(*sends)
    assert [answer.status_code for answer in answers] == [200] * 6
    assert len({answer.json()["user"]["id"] for answer in answers}) == 1
    assert await world.raw["users"].count_documents({"email_lc": "sam@example.com"}) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"id_token": 5, "nonce": "n-1"},
        {"id_token": ["google-token-0"], "nonce": "n-1"},
        {"id_token": "google-token-0"},
        {"nonce": "n-1"},
        {"id_token": "google-token-0", "nonce": None},
    ],
)
async def test_a_google_sign_in_whose_token_or_nonce_is_not_text_is_refused_before_google_is_asked(
    client: httpx.AsyncClient, google: FakeGoogle, body: dict[str, Any]
) -> None:
    asked: list[str] = []

    async def verify(id_token: str, *, nonce: str) -> GoogleIdentity:
        asked.append(id_token)
        return GoogleIdentity("g-x", "x@example.com")

    google.verify = verify  # type: ignore[method-assign]
    assert_error(await client.post(GOOGLE, json=body), 422, "invalid")
    assert asked == []


async def test_me_leaves_out_an_org_being_deleted_and_one_that_is_gone(
    client: httpx.AsyncClient, world: World
) -> None:
    await world.raw["memberships"].insert_one(membership_doc("org_gone", world.a.user_id, "owner"))
    me = bearer(world.a.token)
    listed = (await client.get("/api/v1/me", headers=me)).json()["orgs"]
    assert [org["id"] for org in listed] == [world.a.org_id]

    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "deleting"}})
    assert (await client.get("/api/v1/me", headers=me)).json()["orgs"] == []
