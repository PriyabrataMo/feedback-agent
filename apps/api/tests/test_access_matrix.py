"""
The access matrix (tests/access_matrix.py), cell by cell, against the real app (`create_app`) over a real replica set.

For every route of an organisation and every kind of caller: the answer is the one the matrix gives; a refused
request wrote nothing (no row changed, nothing stored, emailed, queued or sent to a provider); an allowed write did
write; and no answer carries a secret, another organisation's data, or what only an admin may read. Every other
route (sign-in, invite links, the device login, the widget, the public demo, MCP, the dev storage) has its callers
listed one by one. A route the matrix does not list fails `test_every_route_of_the_api_is_in_the_matrix`.

Each cell runs in a world of its own, so an allowed delete in one cell cannot make the next one pass.
"""

import asyncio
import dataclasses
import hashlib
import hmac
import json
import logging
import secrets as stdlib_secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import access_matrix as matrix
import httpx
import pytest
import pytest_asyncio
from access_matrix import (
    KNOWN_BUGS,
    LEVELS,
    ORG_ROUTES,
    PEOPLE,
    ROUTES,
    Case,
    OrgRoute,
    Route,
    expected,
)
from app_kit import (
    MemoryStorage,
    RecordingEmail,
    RecordingWorker,
    ScriptedRealtime,
    bearer,
    sdk_headers,
    services_for,
)
from fastapi import FastAPI, routing
from mongo_spy import CommandSpy
from tenancy_kit import (
    NOW,
    ManualClock,
    World,
    auth_token_doc,
    invite_doc,
    membership_doc,
    password_hash,
    user_doc,
)
from test_integrations import _connection, _destination, _ended_session

from app.main import create_app
from app.realtime.calls import CallReaper
from app.state import Services
from app.tenancy import demo, scopes, tokens, usage
from app.tenancy.errors import Unauthenticated
from app.tenancy.ids import new_id
from app.tenancy.scope import OrgScope, ProjectScope
from app.tenancy.sdk_keys import SdkKeys

pytestmark = pytest.mark.blocking_data_plane  # `create_app` opens the dev project's sqlite store

GITHUB_WEBHOOK_SECRET = "github-app-webhook-secret"
DEMO_ORIGIN = "https://demo.showbug.example"
DEMO_PASSWORD = "the demo account's password"
EVIL = "https://evil.example"


# --- the app, with a Linear and a GitHub that answer -------------------------------------------------


def provider(outbound: list[httpx.Request]) -> Callable[[httpx.Request], httpx.Response]:
    """Linear and GitHub, as far as the routes behind the gate need them. Every call is kept in `outbound`."""

    def handler(request: httpx.Request) -> httpx.Response:
        outbound.append(request)
        if request.url.host == "api.linear.app" and request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "lin_oauth_made", "expires_in": 3600})
        if request.url.host == "api.linear.app":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "organization": {"id": "lin-org", "name": "Alpha on Linear"},
                        "viewer": {"name": "Ann"},
                        "teams": {"nodes": [{"id": "team-1", "key": "ENG", "name": "Engineering"}]},
                        "issueCreate": {
                            "success": True,
                            "issue": {
                                "id": "iss-1",
                                "identifier": "ENG-1",
                                "url": "https://linear.app/alpha/issue/ENG-1",
                            },
                        },
                        "issueArchive": {"success": True},
                    }
                },
            )
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"login": "alpha-bot"})
        return httpx.Response(200, json={})  # a webhook receiver

    return handler


@dataclasses.dataclass
class Stack:
    services: Services
    world: World
    storage: MemoryStorage
    email: RecordingEmail
    worker: RecordingWorker
    realtime: ScriptedRealtime
    outbound: list[httpx.Request]
    app: FastAPI
    client: httpx.AsyncClient

    @asynccontextmanager
    async def variant(
        self, *, disk: bool = False, google: Any = None, **settings: Any
    ) -> AsyncIterator[httpx.AsyncClient]:
        """The same world behind an app with other settings (production, the demo sign-in, the dev disk)."""
        changed = dataclasses.replace(self.services.settings, **settings)
        services = dataclasses.replace(
            self.services, settings=changed, google=google or self.services.google
        )
        app = build(services, self.realtime, self.outbound, disk=disk)
        async with _client(app) as client:
            yield client


def build(
    services: Services, realtime: ScriptedRealtime, outbound: list[httpx.Request], *, disk: bool
) -> FastAPI:
    http = httpx.AsyncClient(transport=httpx.MockTransport(provider(outbound)))
    app = create_app(services.settings, realtime=realtime, ticket_client=http)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    app.state.reaper = CallReaper(realtime, logging.getLogger("test"))
    if not disk:  # recordings in memory, like the rest of the fakes; `disk` keeps the dev disk and its signed URLs
        app.state.local_storage = services.storage
    return app


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await app.state.reaper.aclose()


@pytest_asyncio.fixture
async def services(
    world: World,
    spy: CommandSpy,
    clock: ManualClock,
    storage: MemoryStorage,
    realtime: ScriptedRealtime,
    worker: RecordingWorker,
    email: RecordingEmail,
    tmp_path: Path,
) -> AsyncIterator[Services]:
    """conftest's `services`, with Linear's OAuth app and the GitHub App's webhook secret set, as an environment has."""
    async with services_for(
        world.mongo,
        tmp_path,
        storage=storage,
        realtime=realtime,
        worker=worker,
        clock=clock,
        email=email,
        linear_client_id="linear-client",
        linear_client_secret="linear-client-secret",
        github_app_webhook_secret=GITHUB_WEBHOOK_SECRET,
    ) as built:
        yield built


@pytest_asyncio.fixture
async def stack(
    services: Services,
    world: World,
    storage: MemoryStorage,
    email: RecordingEmail,
    worker: RecordingWorker,
    realtime: ScriptedRealtime,
) -> AsyncIterator[Stack]:
    outbound: list[httpx.Request] = []
    app = build(services, realtime, outbound, disk=False)
    async with _client(app) as client:
        yield Stack(services, world, storage, email, worker, realtime, outbound, app, client)


# --- organisation alpha, with one of everything ------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Person:
    user_id: str
    email: str
    token: str  # a dashboard session


@dataclasses.dataclass
class Seeded:
    """Alpha's people, credentials and things: what a request to any of its routes names."""

    stack: Stack
    org_id: str
    org_slug: str
    project_id: str
    origin: str
    people: dict[str, Person]
    tokens: dict[str, str]  # level -> an API token's secret
    expired_session: str
    token_id: str
    invite_id: str
    owner_invite_id: str
    key_id: str
    connection_id: str
    webhook_id: str
    linear_id: str
    delivery_id: str
    session_id: str
    views: dict[str, str]  # user id -> their own personal view
    comments: dict[str, str]  # user id -> their own comment
    others_shared_view: str
    others_personal_view: str
    others_comment: str
    secrets: frozenset[str]  # in no answer, to anyone
    admin_only: frozenset[str]  # in no answer to a member or a viewer
    other_org: frozenset[str]  # bravo's: in no answer about alpha

    @property
    def target_id(self) -> str:
        return self.people["target"].user_id

    def thing(self, name: str, user_id: str | None) -> str:
        """The seeded thing a path parameter names. A caller with nothing of their own gets someone else's."""
        if name == "self":
            return user_id or self.target_id
        if name == "own_view":
            return self.views.get(user_id or "", self.others_shared_view)
        if name == "own_comment":
            return self.comments.get(user_id or "", self.others_comment)
        direct = {
            "target": self.target_id,
            "co_owner": self.people["co_owner"].user_id,
            "invite": self.invite_id,
            "owner_invite": self.owner_invite_id,
            "others_shared_view": self.others_shared_view,
            "others_personal_view": self.others_personal_view,
            "others_comment": self.others_comment,
            "webhook": self.webhook_id,
            "linear": self.linear_id,
        }
        return direct[name]

    async def caller(self, level: str, scope: str | None) -> tuple[dict[str, str], str | None]:
        """The credential `level` presents, and whose it is (None for nobody's)."""
        people = self.people
        if level in PEOPLE or level == "outsider":
            return bearer(people[level].token), people[level].user_id
        if level == "signed-out":
            return {}, None
        if level == "expired-session":
            return bearer(self.expired_session), people["admin"].user_id
        if level in ("suspended-org", "deleting-org"):
            status = level.removesuffix("-org")
            await self.stack.world.raw["orgs"].update_one(
                {"_id": self.org_id}, {"$set": {"status": status}}
            )
            return bearer(people["owner"].token), people["owner"].user_id
        if level == "token-no-scope" and scope is not None:
            resource = scope.split(":")[0]
            held = [s for s in scopes.SCOPES if s.split(":")[0] != resource]
            secret = await api_token(self.stack.world, self.org_id, people["admin"].user_id, held)
            return bearer(secret), people["admin"].user_id
        makers = {
            "token-of-viewer": "viewer",
            "token-of-owner": "owner",
            "token-other-org": "outsider",
        }
        maker = makers.get(level, "admin")
        return bearer(self.tokens[level]), people[maker].user_id


ALL_SCOPES = tuple(scopes.SCOPES)
READ_SCOPES = tuple(s for s in scopes.SCOPES if s.endswith(":read"))


async def api_token(
    world: World, org_id: str, user_id: str, held: Any, name: str = "Alpha CI token", **over: Any
) -> str:
    """An API token as the API stores one, made directly so each cell has the kind it needs."""
    secret = tokens.new_token(tokens.API)
    await world.raw["api_tokens"].insert_one(
        {
            "_id": new_id("tok"),
            "org_id": org_id,
            "user_id": user_id,
            "name": name,
            "token_hash": tokens.hash_token(secret),
            "hint": secret[-4:],
            "scopes": sorted(held),
            "status": "active",
            "created_at": NOW,
            "expires_at": NOW + timedelta(days=30),
            **over,
        }
    )
    return secret


async def seed(stack: Stack) -> Seeded:
    world, services, raw = stack.world, stack.services, stack.world.raw
    a, b = world.a, world.b
    hashed = await asyncio.to_thread(password_hash)

    def person(label: str) -> Person:
        return Person(
            f"usr_alpha_{label}",
            f"{label}@alpha.example",
            tokens.new_token(tokens.DASHBOARD),
        )

    roles = {
        "co_owner": "owner",
        "admin": "admin",
        "member": "member",
        "viewer": "viewer",
        "target": "member",
    }
    people = {label: person(label) for label in roles}
    expired = tokens.new_token(tokens.DASHBOARD)
    owner_invite = tokens.new_token(tokens.INVITE)
    owner_invite_row = invite_doc(a.org_id, "boss@alpha.example", owner_invite, role="owner")
    await asyncio.gather(
        raw["users"].insert_many(
            [user_doc(p.user_id, p.email, password_hash=hashed) for p in people.values()]
        ),
        raw["memberships"].insert_many(
            [membership_doc(a.org_id, people[label].user_id, role) for label, role in roles.items()]
        ),
        raw["auth_tokens"].insert_many(
            [auth_token_doc(p.token, p.user_id) for p in people.values()]
            + [
                auth_token_doc(
                    expired, people["admin"].user_id, expires_at=NOW - timedelta(minutes=1)
                )
            ]
        ),
        raw["invites"].insert_one(owner_invite_row),
    )
    people["owner"] = Person(a.user_id, a.email, a.token)
    people["outsider"] = Person(b.user_id, b.email, b.token)
    admin, viewer = people["admin"].user_id, people["viewer"].user_id

    made = await asyncio.gather(
        api_token(world, a.org_id, admin, ALL_SCOPES),
        api_token(world, a.org_id, admin, READ_SCOPES),
        api_token(world, a.org_id, viewer, ALL_SCOPES),
        api_token(world, b.org_id, b.user_id, ALL_SCOPES, name="Bravo CI token"),
        api_token(world, a.org_id, admin, ALL_SCOPES, status="revoked", revoked_at=NOW),
        api_token(world, a.org_id, admin, ALL_SCOPES, expires_at=NOW - timedelta(minutes=1)),
        api_token(world, a.org_id, a.user_id, ALL_SCOPES),
    )
    levels = (
        "token",
        "token-read-only",
        "token-of-viewer",
        "token-other-org",
        "token-revoked",
        "token-expired",
        "token-of-owner",
    )
    held = dict(zip(levels, made, strict=True))
    held["token-no-scope"] = held[
        "token"
    ]  # for a route that takes no token at all, any token will do
    token_row = await raw["api_tokens"].find_one({"token_hash": tokens.hash_token(held["token"])})

    connection = await _connection(
        services, world, "linear", account={"id": "lin-org", "name": "Alpha on Linear"}
    )
    hook = await _destination(
        services,
        world,
        "webhook",
        url="https://hooks.alpha.example/in",
        events=["session.completed"],
    )
    linear = await _destination(
        services,
        world,
        "linear",
        connection,
        team_id="team-1",
        team_name="Engineering",
        label_ids=[],
    )
    session_id = await _ended_session(services, world)  # queues a delivery to each of the two
    session = await raw["sessions"].find_one({"_id": session_id})
    stack.storage.objects[f"{session['prefix']}/media/000000.webm"] = (
        b"\x1a\x45\xdf\xa3",
        "video/webm",
    )
    delivery = await raw["deliveries"].find_one(
        {"session_id": session_id, "destination_id": hook["_id"]}
    )
    # The one to Linear ran out of tries, so "send again" has something to send.
    await raw["deliveries"].update_one(
        {"session_id": session_id, "destination_id": linear["_id"]},
        {"$set": {"status": "dead", "done_at": NOW}},
    )

    org = services.mongo.org(OrgScope(a.org_id))
    project = services.mongo.project(ProjectScope(a.org_id, a.project_id))
    views: dict[str, str] = {}
    comments: dict[str, str] = {}

    async def view(owner_id: str, name: str, shared: bool) -> str:
        row = {
            "_id": new_id("viw"),
            "owner_id": owner_id,
            "name": name,
            "shared": shared,
            "filter": {"triage": "open"},
            "created_at": NOW,
            "updated_at": NOW,
        }
        await org.coll("saved_views").insert_one(row)
        return row["_id"]

    async def comment(author_id: str, body: str) -> str:
        row = {
            "_id": new_id("cmt"),
            "session_id": session_id,
            "author_id": author_id,
            "body": body,
            "at_ms": None,
            "mentions": [],
            "created_at": NOW,
        }
        await project.coll("comments").insert_one(row)
        return row["_id"]

    for label in PEOPLE:
        user_id = people[label].user_id
        views[user_id] = await view(user_id, f"Mine ({label})", False)
        comments[user_id] = await comment(user_id, f"Seen it too ({label})")
    target = people["target"].user_id
    shared = await view(target, "Target's shared view", True)
    personal = await view(target, "Target's private view", False)
    theirs = await comment(target, "Target's own words")

    invite = await raw["invites"].find_one({"org_id": a.org_id, "role": "member"})
    key = await raw["project_keys"].find_one({"project_id": a.project_id})
    org_row = await raw["orgs"].find_one({"_id": a.org_id})
    dashboard_tokens = {p.token for p in people.values()} | {expired}
    return Seeded(
        stack=stack,
        org_id=a.org_id,
        org_slug=org_row["slug"],
        project_id=a.project_id,
        origin=a.origin,
        people=people,
        tokens=held,
        expired_session=expired,
        token_id=token_row["_id"],
        invite_id=invite["_id"],
        owner_invite_id=owner_invite_row["_id"],
        key_id=key["_id"],
        connection_id=connection["_id"],
        webhook_id=hook["_id"],
        linear_id=linear["_id"],
        delivery_id=delivery["_id"],
        session_id=session_id,
        views=views,
        comments=comments,
        others_shared_view=shared,
        others_personal_view=personal,
        others_comment=theirs,
        secrets=frozenset(
            {
                "linear-secret-value",
                "webhook-secret-value",
                a.invite_token,
                owner_invite,
                *held.values(),
                *dashboard_tokens,
                "secret_enc",
                "token_hash",
                "password_hash",
                "session_token_hash",
                "refresh_enc",
            }
        ),
        admin_only=frozenset({"new@alpha.example", "boss@alpha.example", "Alpha CI token"}),
        other_org=frozenset(
            {
                b.org_id,
                b.project_id,
                b.email,
                b.public_key,
                b.origin,
                "Bravo CI token",
                "new@bravo.example",
            }
        ),
    )


# --- what a request changed --------------------------------------------------------------------------

# Presenting a credential stamps when it was last used; that is not the request's doing.
_STAMPS = {"auth_tokens": ("last_used_at",), "api_tokens": ("last_used_at",)}


async def rows(raw: Any) -> dict[str, list[dict[str, Any]]]:
    """Every row of every collection, without the last-use stamps."""
    names = sorted(n for n in await raw.list_collection_names() if n != "schema_migrations")
    found = await asyncio.gather(*(raw[name].find({}).to_list(None) for name in names))
    out: dict[str, list[dict[str, Any]]] = {}
    for name, docs in zip(names, found, strict=True):
        for doc in docs:
            for stamp in _STAMPS.get(name, ()):
                doc.pop(stamp, None)
        out[name] = sorted(docs, key=lambda doc: str(doc["_id"]))
    return out


def differing(before: dict[str, list[Any]], after: dict[str, list[Any]]) -> list[str]:
    return sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )


def answer(response: httpx.Response) -> matrix.Cell:
    """The status and, for a refusal, its error code, in either of the API's two error shapes."""
    if response.status_code < 400:
        return matrix.Cell(response.status_code)
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return matrix.Cell(response.status_code)
    code = error.get("code") if isinstance(error, dict) else error
    return matrix.Cell(response.status_code, code if isinstance(code, str) else None)


# --- an organisation's routes ------------------------------------------------------------------------

_USUAL = {
    "user_id": "target",
    "invite_id": "invite",
    "view_id": "own_view",
    "comment_id": "own_comment",
    "destination_id": "webhook",
}


def _cell(route: OrgRoute, level: str) -> Any:
    known = KNOWN_BUGS.get((route.id, level))
    reason = f"{known[0]}: {known[1]}" if known else ""
    marks = [pytest.mark.xfail(reason=reason, strict=False)] if known else []
    return pytest.param(route, level, id=f"{route.id} as {level}", marks=marks)


CELLS = [_cell(route, level) for route in ORG_ROUTES for level in LEVELS]


def _made(maker: matrix.Maker, seeded: Seeded) -> Any:
    return maker(seeded) if callable(maker) else maker


async def call(
    seeded: Seeded, route: OrgRoute, headers: dict[str, str], user_id: str | None
) -> httpx.Response:
    names = {**_USUAL, **route.fill}
    url = route.full_path.format(
        org_id=seeded.org_id,
        project_id=seeded.project_id,
        key_id=seeded.key_id,
        token_id=seeded.token_id,
        connection_id=seeded.connection_id,
        delivery_id=seeded.delivery_id,
        session_id=seeded.session_id,
        provider="linear",
        **{param: seeded.thing(name, user_id) for param, name in names.items()},
    )
    sends: dict[str, Any] = {}
    body = _made(route.body, seeded)
    if body is not None or route.method in ("POST", "PATCH", "PUT"):
        sends["json"] = body or {}
    if (query := _made(route.query, seeded)) is not None:
        sends["params"] = query
    return await seeded.stack.client.request(route.method, url, headers=headers, **sends)


def may_read_admin_things(level: str) -> bool:
    return level in (
        "owner",
        "admin",
        "token",
        "token-of-owner",
        "token-read-only",
        "token-no-scope",
    )


@pytest.mark.parametrize(("route", "level"), CELLS)
async def test_an_org_route_answers_each_caller_as_the_matrix_says(
    stack: Stack, route: OrgRoute, level: str
) -> None:
    seeded = await seed(stack)
    want = expected(route, level)
    headers, user_id = await seeded.caller(level, route.scope)
    before = await rows(stack.world.raw)
    stored = dict(stack.storage.objects)

    response = await call(seeded, route, headers, user_id)

    assert answer(response) == want, response.text
    after = await rows(stack.world.raw)
    if not want.allowed:
        assert differing(before, after) == [], "a refused request wrote to the database"
        assert stack.storage.objects == stored, "a refused request changed what is stored"
        assert stack.email.sent == [] and stack.worker.wakes == 0
        assert stack.outbound == [], [str(r.url) for r in stack.outbound]
        return
    if route.method != "GET":
        assert differing(before, after), "an allowed write changed nothing"
    banned = seeded.secrets | seeded.other_org
    if not may_read_admin_things(level):
        banned |= seeded.admin_only
    leaked = sorted(text for text in banned if text in response.text)
    assert not leaked, f"the answer carries {leaked}"


async def test_usage_is_the_organisations_own_and_never_carries_a_cost(stack: Stack) -> None:
    """The cells say who reads the usage. This is what they read: their own numbers, and no estimated cost."""
    seeded = await seed(stack)
    a, b = stack.world.a, stack.world.b
    mongo = stack.services.mongo
    for n in range(2):
        mine = ProjectScope(a.org_id, a.project_id)
        await usage.record(mongo, mine, "report.completed", f"mine-{n}", at=NOW)
    for n in range(5):
        theirs = ProjectScope(b.org_id, b.project_id)
        await usage.record(mongo, theirs, "report.completed", f"theirs-{n}", at=NOW)
    for level in ("owner", "admin", "token", "token-of-owner", "token-read-only"):
        headers, _ = await seeded.caller(level, "usage:read")
        response = await stack.client.get(f"/api/v1/orgs/{a.org_id}/usage", headers=headers)
        assert response.status_code == 200, (level, response.text)
        body = response.json()
        assert body["meters"]["reports"]["used"] == 2, level
        counted = {p["projectId"]: p["reports"] for p in body["byProject"] if p["reports"]}
        assert counted == {a.project_id: 2}, level
        assert "cost" not in response.text.lower(), level
        assert b.org_id not in response.text and b.project_id not in response.text, level


def test_the_matrix_has_a_row_for_each_role_and_scope_rule() -> None:
    """The table is big enough to mean something, and every scope the API has guards at least one row."""
    assert len(CELLS) >= 1300
    assert {route_id for route_id, _ in KNOWN_BUGS} <= {route.id for route in ORG_ROUTES}
    used = {route.scope for route in ORG_ROUTES} - {None}
    assert used == set(scopes.SCOPES)
    for role in matrix.ROLES:
        assert any(route.role == role for route in ORG_ROUTES), role


# --- the routes the matrix must list ----------------------------------------------------------------


def test_every_route_of_the_api_is_in_the_matrix(services: Services) -> None:
    """A new route with no row here, or a row whose route is gone, fails: decide who may call it, then list it."""
    app = create_app(services.settings)
    served = {
        (method, route.path)
        for route in routing.iter_route_contexts(app.routes)
        for method in getattr(route, "methods", None) or ()
        if method not in ("HEAD", "OPTIONS")
    }
    assert len(served) >= 95
    assert served - matrix.listed() == set(), "routes with no row in tests/access_matrix.py"
    assert matrix.listed() - served == set(), "rows for routes the API no longer has"


def test_the_access_document_is_the_matrix_rendered() -> None:
    page = Path(__file__).resolve().parents[3] / "docs" / "access-control.md"
    assert page.read_text() == matrix.render(), (
        "docs/access-control.md is out of date: "
        "cd apps/api && uv run python tests/access_matrix.py > ../../docs/access-control.md"
    )


# --- every other route: who is calling ---------------------------------------------------------------


@dataclasses.dataclass
class Ctx:
    stack: Stack
    seeded: Seeded
    before: dict[str, list[dict[str, Any]]] = dataclasses.field(default_factory=dict)

    async def ready(self) -> None:
        """The scene is set: what the request under test changes is counted from here."""
        self.before = await rows(self.raw)
        self.stack.outbound.clear()

    @property
    def client(self) -> httpx.AsyncClient:
        return self.stack.client

    @property
    def raw(self) -> Any:
        return self.stack.world.raw

    def session(self, who: str) -> dict[str, str]:
        return bearer(self.seeded.people[who].token)

    def token(self, level: str = "token") -> dict[str, str]:
        return bearer(self.seeded.tokens[level])


Sender = Callable[[Ctx], Awaitable[httpx.Response]]
SENDERS: dict[str, Sender] = {}
# Refusals that are meant to leave a mark, and why.
WRITES_WHEN_REFUSED = {
    "device_wait": "the poll is noted, so a terminal that polls too fast can be told to slow down",
    "device_collect_twice": "the first poll, which this follows, collected the token",
    "device_denied": "the request was denied first, which is the row's change",
    "oauth_other_user": "a state is single-use: presenting it spends it, whoever presents it",
    "invite_preview_used": "the invite was accepted first, which is the change",
    "invite_accept_used": "the invite was accepted first, which is the change",
}


def sender(fn: Sender) -> Sender:
    SENDERS[fn.__name__] = fn
    return fn


# health and description


@sender
async def healthz(c: Ctx) -> httpx.Response:
    return await c.client.get("/healthz")


@sender
async def readyz(c: Ctx) -> httpx.Response:
    response = await c.client.get("/readyz")
    # Counts only: nothing that names an organisation, a project or a person.
    assert not any(text in response.text for text in ("org_", "prj_", "usr_", "@"))
    return response


@sender
async def openapi(c: Ctx) -> httpx.Response:
    return await c.client.get("/api/v1/openapi.json")


# sign-in and account


@sender
async def auth_methods(c: Ctx) -> httpx.Response:
    return await c.client.get("/api/v1/auth/methods")


@sender
async def google_off(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/auth/google", json={"id_token": "x", "nonce": "n"})


class _NoGoogleToken:
    async def verify(self, id_token: str, *, nonce: str) -> Any:
        raise Unauthenticated("invalid_google_token")  # what the real verifier answers a bad token


@sender
async def google_bad(c: Ctx) -> httpx.Response:
    async with c.stack.variant(google=_NoGoogleToken()) as client:
        return await client.post("/api/v1/auth/google", json={"id_token": "forged", "nonce": "n"})


@sender
async def dev_sign_in(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/auth/dev", json={"email": "newcomer@example.com"})


@sender
async def dev_sign_in_production(c: Ctx) -> httpx.Response:
    async with c.stack.variant(environment="production") as client:
        return await client.post("/api/v1/auth/dev", json={"email": c.seeded.people["owner"].email})


async def _demo_login(c: Ctx, password: str) -> httpx.Response:
    async with c.stack.variant(
        demo_login_email="demo@showbug.example",
        demo_login_password_hash=await c.stack.services.hasher.hash(DEMO_PASSWORD),
    ) as client:
        body = {"email": "demo@showbug.example", "password": password}
        return await client.post("/api/v1/auth/demo", json=body)


@sender
async def demo_login_off(c: Ctx) -> httpx.Response:
    body = {"email": c.seeded.people["owner"].email, "password": DEMO_PASSWORD}
    return await c.client.post("/api/v1/auth/demo", json=body)


@sender
async def demo_login_wrong(c: Ctx) -> httpx.Response:
    return await _demo_login(c, "not the password")


@sender
async def demo_login_right(c: Ctx) -> httpx.Response:
    return await _demo_login(c, DEMO_PASSWORD)


@sender
async def logout(c: Ctx) -> httpx.Response:
    response = await c.client.post("/api/v1/auth/logout", headers=c.session("member"))
    # That session is over, and only that one.
    assert (await c.client.get("/api/v1/me", headers=c.session("member"))).status_code == 401
    assert (await c.client.get("/api/v1/me", headers=c.session("viewer"))).status_code == 200
    return response


@sender
async def logout_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/auth/logout")


@sender
async def logout_token(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/auth/logout", headers=c.token())


@sender
async def me(c: Ctx) -> httpx.Response:
    response = await c.client.get("/api/v1/me", headers=c.session("outsider"))
    assert [org["id"] for org in response.json()["orgs"]] == [c.stack.world.b.org_id]
    assert c.seeded.org_id not in response.text
    return response


@sender
async def me_token(c: Ctx) -> httpx.Response:
    # The admin who made the token is also given a seat in bravo: the token still names only alpha.
    b = c.stack.world.b
    await c.raw["memberships"].insert_one(
        membership_doc(b.org_id, c.seeded.people["admin"].user_id, "owner")
    )
    response = await c.client.get("/api/v1/me", headers=c.token())
    assert [org["id"] for org in response.json()["orgs"]] == [c.seeded.org_id]
    assert response.json()["orgs"][0]["role"] == "admin"
    assert c.seeded.tokens["token"] not in response.text
    return response


@sender
async def me_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.get("/api/v1/me")


@sender
async def me_expired(c: Ctx) -> httpx.Response:
    return await c.client.get("/api/v1/me", headers=bearer(c.seeded.expired_session))


@sender
async def me_revoked(c: Ctx) -> httpx.Response:
    return await c.client.get("/api/v1/me", headers=c.token("token-revoked"))


@sender
async def me_disabled(c: Ctx) -> httpx.Response:
    viewer = c.seeded.people["viewer"]
    await c.raw["users"].update_one({"_id": viewer.user_id}, {"$set": {"status": "disabled"}})
    await c.ready()
    return await c.client.get("/api/v1/me", headers=bearer(viewer.token))


@sender
async def create_org(c: Ctx) -> httpx.Response:
    response = await c.client.post(
        "/api/v1/orgs", json={"name": "Charlie"}, headers=c.session("viewer")
    )
    assert response.json()["role"] == "owner"  # of the new one, and still a viewer of alpha
    return response


@sender
async def create_org_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/orgs", json={"name": "Charlie"})


@sender
async def create_org_token(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/orgs", json={"name": "Charlie"}, headers=c.token())


# invite links


async def _invited(c: Ctx) -> dict[str, str]:
    """The person alpha's pending invite is addressed to, with an account and signed in."""
    token = tokens.new_token(tokens.DASHBOARD)
    await c.raw["users"].insert_one(user_doc("usr_invited", "new@alpha.example"))
    await c.raw["auth_tokens"].insert_one(auth_token_doc(token, "usr_invited"))
    await c.ready()
    return bearer(token)


async def _invite(c: Ctx, **change: Any) -> str:
    if change:
        await c.raw["invites"].update_one({"_id": c.seeded.invite_id}, {"$set": change})
        await c.ready()
    return c.stack.world.a.invite_token


async def _seat(c: Ctx, user_id: str) -> Any:
    return await c.raw["memberships"].find_one({"org_id": c.seeded.org_id, "user_id": user_id})


@sender
async def invite_preview(c: Ctx) -> httpx.Response:
    response = await c.client.get(f"/api/v1/invites/{await _invite(c)}")
    assert set(response.json()) == {"orgId", "orgName", "email", "role", "expiresAt"}
    return response


@sender
async def invite_preview_unknown(c: Ctx) -> httpx.Response:
    return await c.client.get(f"/api/v1/invites/{tokens.new_token(tokens.INVITE)}")


@sender
async def invite_preview_expired(c: Ctx) -> httpx.Response:
    link = await _invite(c, expires_at=NOW - timedelta(seconds=1))
    return await c.client.get(f"/api/v1/invites/{link}")


@sender
async def invite_preview_revoked(c: Ctx) -> httpx.Response:
    return await c.client.get(f"/api/v1/invites/{await _invite(c, status='revoked')}")


@sender
async def invite_preview_used(c: Ctx) -> httpx.Response:
    link = await _invite(c)
    used = await c.client.post(f"/api/v1/invites/{link}/accept", headers=await _invited(c))
    assert used.status_code == 200
    return await c.client.get(f"/api/v1/invites/{link}")


@sender
async def invite_accept(c: Ctx) -> httpx.Response:
    response = await c.client.post(
        f"/api/v1/invites/{await _invite(c)}/accept", headers=await _invited(c)
    )
    assert response.json() == {"orgId": c.seeded.org_id, "role": "member"}
    assert (await _seat(c, "usr_invited"))["role"] == "member"
    return response


@sender
async def invite_accept_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.post(f"/api/v1/invites/{await _invite(c)}/accept")


@sender
async def invite_accept_wrong(c: Ctx) -> httpx.Response:
    """A forwarded link is useless to anyone but the invited address."""
    response = await c.client.post(
        f"/api/v1/invites/{await _invite(c)}/accept", headers=c.session("outsider")
    )
    assert await _seat(c, c.seeded.people["outsider"].user_id) is None
    return response


@sender
async def invite_accept_token(c: Ctx) -> httpx.Response:
    return await c.client.post(
        f"/api/v1/invites/{await _invite(c)}/accept", headers=c.token("token-other-org")
    )


@sender
async def invite_accept_expired(c: Ctx) -> httpx.Response:
    link = await _invite(c, expires_at=NOW - timedelta(seconds=1))
    response = await c.client.post(f"/api/v1/invites/{link}/accept", headers=await _invited(c))
    assert await _seat(c, "usr_invited") is None
    return response


@sender
async def invite_accept_revoked(c: Ctx) -> httpx.Response:
    link = await _invite(c, status="revoked")
    response = await c.client.post(f"/api/v1/invites/{link}/accept", headers=await _invited(c))
    assert await _seat(c, "usr_invited") is None
    return response


@sender
async def invite_accept_used(c: Ctx) -> httpx.Response:
    link, invited = await _invite(c), await _invited(c)
    assert (
        await c.client.post(f"/api/v1/invites/{link}/accept", headers=invited)
    ).status_code == 200
    # Removed, they cannot walk back in with the old link.
    await c.raw["memberships"].delete_one({"org_id": c.seeded.org_id, "user_id": "usr_invited"})
    response = await c.client.post(f"/api/v1/invites/{link}/accept", headers=invited)
    assert await _seat(c, "usr_invited") is None
    return response


# the device login


async def _device(c: Ctx) -> dict[str, Any]:
    started = await c.client.post("/api/v1/device/code", json={"clientName": "Showbug CLI"})
    assert started.status_code == 200, started.text
    await c.ready()
    return started.json()


async def _approve(c: Ctx, who: dict[str, str], org_id: str | None = None) -> httpx.Response:
    asked = await _device(c)
    return await c.client.post(
        f"/api/v1/device/requests/{asked['userCode']}/approve",
        json={"orgId": org_id or c.seeded.org_id},
        headers=who,
    )


def _poll(c: Ctx, device_code: str) -> Awaitable[httpx.Response]:
    return c.client.post("/api/v1/device/token", json={"deviceCode": device_code})


@sender
async def device_start(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/device/code", json={})


@sender
async def device_wait(c: Ctx) -> httpx.Response:
    return await _poll(c, (await _device(c))["deviceCode"])


async def _approved(c: Ctx) -> str:
    asked = await _device(c)
    approved = await c.client.post(
        f"/api/v1/device/requests/{asked['userCode']}/approve",
        json={"orgId": c.seeded.org_id},
        headers=c.session("admin"),
    )
    assert approved.status_code == 200, approved.text
    return str(asked["deviceCode"])


@sender
async def device_collect(c: Ctx) -> httpx.Response:
    response = await _poll(c, await _approved(c))
    made = response.json()
    # The default is read-only, for the organisation that was picked, as the admin who approved.
    assert made["orgId"] == c.seeded.org_id and all(s.endswith(":read") for s in made["scopes"])
    seen = await c.client.get("/api/v1/me", headers=bearer(made["token"]))
    assert seen.json()["user"]["id"] == c.seeded.people["admin"].user_id
    return response


@sender
async def device_collect_twice(c: Ctx) -> httpx.Response:
    code = await _approved(c)
    assert (await _poll(c, code)).status_code == 200
    return await _poll(c, code)


@sender
async def device_unknown(c: Ctx) -> httpx.Response:
    return await _poll(c, stdlib_secrets.token_urlsafe(32))


@sender
async def device_denied(c: Ctx) -> httpx.Response:
    asked = await _device(c)
    denied = await c.client.post(
        f"/api/v1/device/requests/{asked['userCode']}/deny", headers=c.session("viewer")
    )
    assert denied.status_code == 200
    return await _poll(c, asked["deviceCode"])


@sender
async def device_describe(c: Ctx) -> httpx.Response:
    asked = await _device(c)
    url = f"/api/v1/device/requests/{asked['userCode']}"
    response = await c.client.get(url, headers=c.session("member"))
    assert response.json()["orgs"] == []  # a member approves for no organisation
    admin = await c.client.get(url, headers=c.session("admin"))
    assert [org["id"] for org in admin.json()["orgs"]] == [c.seeded.org_id]
    assert asked["deviceCode"] not in response.text + admin.text
    return response


@sender
async def device_describe_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.get(f"/api/v1/device/requests/{(await _device(c))['userCode']}")


@sender
async def device_describe_token(c: Ctx) -> httpx.Response:
    asked = await _device(c)
    return await c.client.get(f"/api/v1/device/requests/{asked['userCode']}", headers=c.token())


@sender
async def device_describe_unknown(c: Ctx) -> httpx.Response:
    return await c.client.get("/api/v1/device/requests/BCDF-GHJK", headers=c.session("owner"))


@sender
async def device_approve_owner(c: Ctx) -> httpx.Response:
    return await _approve(c, c.session("owner"))


@sender
async def device_approve_admin(c: Ctx) -> httpx.Response:
    return await _approve(c, c.session("admin"))


@sender
async def device_approve_member(c: Ctx) -> httpx.Response:
    return await _approve(c, c.session("member"))


@sender
async def device_approve_viewer(c: Ctx) -> httpx.Response:
    return await _approve(c, c.session("viewer"))


@sender
async def device_approve_outsider(c: Ctx) -> httpx.Response:
    return await _approve(c, c.session("outsider"))


@sender
async def device_approve_signed_out(c: Ctx) -> httpx.Response:
    return await _approve(c, {})


@sender
async def device_approve_token(c: Ctx) -> httpx.Response:
    return await _approve(c, c.token())


@sender
async def device_deny(c: Ctx) -> httpx.Response:
    asked = await _device(c)
    return await c.client.post(
        f"/api/v1/device/requests/{asked['userCode']}/deny", headers=c.session("viewer")
    )


@sender
async def device_deny_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.post(f"/api/v1/device/requests/{(await _device(c))['userCode']}/deny")


@sender
async def device_deny_token(c: Ctx) -> httpx.Response:
    asked = await _device(c)
    return await c.client.post(
        f"/api/v1/device/requests/{asked['userCode']}/deny", headers=c.token()
    )


# integration callbacks

COMPLETE = "/api/v1/integrations/oauth/complete"


async def _oauth_state(c: Ctx) -> dict[str, str]:
    """An admin starts connecting Linear; this is what Linear sends the browser back with."""
    started = await c.client.post(
        f"/api/v1/orgs/{c.seeded.org_id}/connections/linear/oauth",
        json={},
        headers=c.session("admin"),
    )
    assert started.status_code == 200, started.text
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]
    await c.ready()
    return {"provider": "linear", "state": state, "code": "code-from-linear"}


@sender
async def oauth_complete(c: Ctx) -> httpx.Response:
    response = await c.client.post(COMPLETE, json=await _oauth_state(c), headers=c.session("admin"))
    assert response.json()["orgId"] == c.seeded.org_id
    assert "lin_oauth_made" not in response.text
    return response


@sender
async def oauth_other_user(c: Ctx) -> httpx.Response:
    response = await c.client.post(COMPLETE, json=await _oauth_state(c), headers=c.session("owner"))
    assert c.stack.outbound == []  # the code was never exchanged
    assert await c.raw["connections"].count_documents({"org_id": c.seeded.org_id}) == 1
    return response


@sender
async def oauth_unknown_state(c: Ctx) -> httpx.Response:
    body = {"provider": "linear", "state": stdlib_secrets.token_urlsafe(32), "code": "x"}
    return await c.client.post(COMPLETE, json=body, headers=c.session("admin"))


@sender
async def oauth_signed_out(c: Ctx) -> httpx.Response:
    return await c.client.post(COMPLETE, json=await _oauth_state(c))


@sender
async def oauth_token(c: Ctx) -> httpx.Response:
    return await c.client.post(COMPLETE, json=await _oauth_state(c), headers=c.token())


def _github(signature: str | None) -> tuple[bytes, dict[str, str]]:
    body = json.dumps({"action": "suspend", "installation": {"id": 4242}}).encode()
    headers = {"x-github-event": "installation", "content-type": "application/json"}
    if signature is not None:
        made = hmac.new(signature.encode(), body, hashlib.sha256).hexdigest()
        headers["x-hub-signature-256"] = f"sha256={made}"
    return body, headers


async def _installed(c: Ctx) -> None:
    await _connection(
        c.stack.services, c.stack.world, "github", auth="app", config={"installation_id": "4242"}
    )
    await c.ready()


async def _github_status(c: Ctx) -> str:
    row = await c.raw["connections"].find_one({"config.installation_id": "4242"})
    return str(row["status"])


@sender
async def github_webhook(c: Ctx) -> httpx.Response:
    await _installed(c)
    body, headers = _github(GITHUB_WEBHOOK_SECRET)
    response = await c.client.post(
        "/api/v1/integrations/github/webhook", content=body, headers=headers
    )
    assert await _github_status(c) == "error"
    return response


@sender
async def github_webhook_unsigned(c: Ctx) -> httpx.Response:
    await _installed(c)
    body, headers = _github(None)
    response = await c.client.post(
        "/api/v1/integrations/github/webhook", content=body, headers=headers
    )
    assert await _github_status(c) == "active"
    return response


@sender
async def github_webhook_forged(c: Ctx) -> httpx.Response:
    await _installed(c)
    body, headers = _github("a secret that is not the App's")
    response = await c.client.post(
        "/api/v1/integrations/github/webhook", content=body, headers=headers
    )
    assert await _github_status(c) == "active"
    return response


# MCP


async def _tools(c: Ctx, headers: dict[str, str]) -> httpx.Response:
    return await c.client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers
    )


@sender
async def mcp_token(c: Ctx) -> httpx.Response:
    response = await _tools(c, c.token())
    every = {tool["name"] for tool in response.json()["result"]["tools"]}
    readable = {
        tool["name"]
        for tool in (await _tools(c, c.token("token-read-only"))).json()["result"]["tools"]
    }
    # A token is offered only what its scopes allow, and never the session-only operations.
    assert "create_project" in every and "create_project" not in readable
    assert "list_projects" in readable
    assert not every & {"create_api_token", "list_api_tokens", "revoke_api_token", "delete_session"}
    # A tool it is not offered is refused all the same.
    call_ = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "create_project", "arguments": {"name": "By a reader"}},
    }
    refused = await c.client.post("/mcp", json=call_, headers=c.token("token-read-only"))
    assert refused.json()["result"]["isError"] is True
    assert "insufficient_scope" in refused.json()["result"]["content"][0]["text"]
    assert await c.raw["projects"].count_documents({"name": "By a reader"}) == 0
    return response


@sender
async def mcp_session(c: Ctx) -> httpx.Response:
    return await _tools(c, c.session("owner"))


@sender
async def mcp_signed_out(c: Ctx) -> httpx.Response:
    return await _tools(c, {})


@sender
async def mcp_revoked(c: Ctx) -> httpx.Response:
    return await _tools(c, c.token("token-revoked"))


@sender
async def mcp_get(c: Ctx) -> httpx.Response:
    return await c.client.get("/mcp", headers=c.token())


@sender
async def mcp_delete(c: Ctx) -> httpx.Response:
    return await c.client.delete("/mcp", headers=c.token())


# the widget: a public key and an Origin

START = "/api/v1/sessions"


def _own(c: Ctx) -> dict[str, str]:
    a = c.stack.world.a
    return sdk_headers(a.public_key, origin=a.origin)


async def _key_status(c: Ctx, status: str) -> None:
    await c.raw["project_keys"].update_one({"_id": c.seeded.key_id}, {"$set": {"status": status}})
    await c.ready()


@sender
async def sdk_start(c: Ctx) -> httpx.Response:
    response = await c.client.post(START, json={"url": c.seeded.origin + "/cart"}, headers=_own(c))
    row = await c.raw["sessions"].find_one({"_id": response.json()["sessionId"]})
    assert (row["org_id"], row["project_id"]) == (c.seeded.org_id, c.seeded.project_id)
    return response


@sender
async def sdk_wrong_origin(c: Ctx) -> httpx.Response:
    return await c.client.post(
        START, json={}, headers=sdk_headers(c.stack.world.a.public_key, origin=EVIL)
    )


@sender
async def sdk_no_origin(c: Ctx) -> httpx.Response:
    return await c.client.post(START, json={}, headers=sdk_headers(c.stack.world.a.public_key))


@sender
async def sdk_revoked_key(c: Ctx) -> httpx.Response:
    await _key_status(c, "revoked")
    return await c.client.post(START, json={}, headers=_own(c))


@sender
async def sdk_cross_origin(c: Ctx) -> httpx.Response:
    a = c.stack.world.a
    return await c.client.post(START, json={}, headers=sdk_headers(a.public_key, origin=a.origin2))


@sender
async def sdk_unknown_key(c: Ctx) -> httpx.Response:
    headers = sdk_headers(tokens.new_public_key(), origin=c.seeded.origin)
    return await c.client.post(START, json={}, headers=headers)


@sender
async def sdk_no_key(c: Ctx) -> httpx.Response:
    return await c.client.post(START, json={}, headers={"Origin": c.seeded.origin})


@sender
async def sdk_suspended_project(c: Ctx) -> httpx.Response:
    await c.raw["projects"].update_one(
        {"_id": c.seeded.project_id}, {"$set": {"status": "suspended"}}
    )
    await c.ready()
    return await c.client.post(START, json={}, headers=_own(c))


@sender
async def sdk_suspended_org(c: Ctx) -> httpx.Response:
    await c.raw["orgs"].update_one({"_id": c.seeded.org_id}, {"$set": {"status": "suspended"}})
    await c.ready()
    return await c.client.post(START, json={}, headers=_own(c))


@sender
async def sdk_deleting_org(c: Ctx) -> httpx.Response:
    await c.raw["orgs"].update_one({"_id": c.seeded.org_id}, {"$set": {"status": "deleting"}})
    await c.ready()
    return await c.client.post(START, json={}, headers=_own(c))


@sender
async def sdk_bearer_only(c: Ctx) -> httpx.Response:
    headers = {**c.session("owner"), "Origin": c.seeded.origin}
    return await c.client.post(START, json={}, headers=headers)


@sender
async def sdk_dev_key_production(c: Ctx) -> httpx.Response:
    async with c.stack.variant(environment="production") as client:
        headers = sdk_headers("pk_dev_demo", origin="http://localhost:3000")
        return await client.post(START, json={}, headers=headers)


# What the widget sends to each route of a session it started (the seeded one, still recording).
_STEPS: dict[str, tuple[str, dict[str, Any]]] = {
    "realtime": ("realtime", {"content": b"v=0 an offer"}),
    "upload": ("upload-url", {"json": {"seq": 0, "size": 1000, "contentType": "video/webm"}}),
    "events": ("events", {"json": {"seq": 0, "events": [{"type": 4, "data": {}}]}}),
    "end": ("end", {"json": {"transcript": [{"role": "user", "text": "It broke", "at": 1}]}}),
}


def _session_senders(step: str) -> None:
    path, sends = _STEPS[step]

    def post(c: Ctx, headers: dict[str, str]) -> Awaitable[httpx.Response]:
        session_id = c.stack.world.a.session_ids[0]  # active, in alpha's first project
        return c.client.post(f"{START}/{session_id}/{path}", headers=headers, **sends)

    async def own(c: Ctx) -> httpx.Response:
        return await post(c, _own(c))

    async def other_org(c: Ctx) -> httpx.Response:
        b = c.stack.world.b
        return await post(c, sdk_headers(b.public_key, origin=b.origin))

    async def other_project(c: Ctx) -> httpx.Response:
        a = c.stack.world.a
        return await post(c, sdk_headers(a.public_key2, origin=a.origin2))

    async def wrong_origin(c: Ctx) -> httpx.Response:
        return await post(c, sdk_headers(c.stack.world.a.public_key, origin=EVIL))

    async def no_origin(c: Ctx) -> httpx.Response:
        return await post(c, sdk_headers(c.stack.world.a.public_key))

    async def revoked_key(c: Ctx) -> httpx.Response:
        await _key_status(c, "revoked")
        return await post(c, _own(c))

    for fn in (own, other_org, other_project, wrong_origin, no_origin, revoked_key):
        SENDERS[f"sdk_{step}_{fn.__name__}"] = fn


for _step in _STEPS:
    _session_senders(_step)


# the public demo


async def _demo(c: Ctx) -> dict[str, str]:
    """The demo's project, as `demo-setup` makes it; the headers its page sends."""
    made = await demo.setup(c.stack.services, "demo-owner@showbug.example", DEMO_ORIGIN)
    await c.ready()
    return sdk_headers(made["publicKey"], origin=DEMO_ORIGIN)


async def _visit(c: Ctx, headers: dict[str, str]) -> tuple[str, str]:
    started = await c.client.post(START, json={}, headers=headers)
    assert started.status_code == 201, started.text
    await c.ready()
    return started.json()["sessionId"], started.json()["viewToken"]


def _view(
    c: Ctx, headers: dict[str, str], session_id: str, token: Any
) -> Awaitable[httpx.Response]:
    body = {} if token is None else {"token": token}
    return c.client.post(f"/api/v1/demo/sessions/{session_id}", json=body, headers=headers)


@sender
async def demo_status(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/demo/status", headers=await _demo(c))


@sender
async def demo_status_customer(c: Ctx) -> httpx.Response:
    return await c.client.post("/api/v1/demo/status", headers=_own(c))


@sender
async def demo_status_origin(c: Ctx) -> httpx.Response:
    headers = {**await _demo(c), "Origin": EVIL}
    return await c.client.post("/api/v1/demo/status", headers=headers)


@sender
async def demo_status_unknown(c: Ctx) -> httpx.Response:
    headers = sdk_headers(tokens.new_public_key(), origin=DEMO_ORIGIN)
    return await c.client.post("/api/v1/demo/status", headers=headers)


@sender
async def demo_view(c: Ctx) -> httpx.Response:
    headers = await _demo(c)
    session_id, token = await _visit(c, headers)
    response = await _view(c, headers, session_id, token)
    row = await c.raw["sessions"].find_one({"_id": session_id})
    hidden = (row["prefix"], row["org_id"], row["project_id"], "ip_hash", "user_agent", "userAgent")
    assert not any(text in response.text for text in hidden)
    return response


@sender
async def demo_view_wrong(c: Ctx) -> httpx.Response:
    headers = await _demo(c)
    session_id, _ = await _visit(c, headers)
    return await _view(c, headers, session_id, demo.new_view_token()[0])


@sender
async def demo_view_none(c: Ctx) -> httpx.Response:
    headers = await _demo(c)
    session_id, _ = await _visit(c, headers)
    return await _view(c, headers, session_id, None)


@sender
async def demo_view_other_visitor(c: Ctx) -> httpx.Response:
    headers = await _demo(c)
    session_id, _ = await _visit(c, headers)
    _, someone_elses = await _visit(c, headers)
    return await _view(c, headers, session_id, someone_elses)


@sender
async def demo_view_customer(c: Ctx) -> httpx.Response:
    _, token = await _visit(c, await _demo(c))
    return await _view(c, _own(c), c.seeded.session_id, token)


@sender
async def demo_view_customer_session(c: Ctx) -> httpx.Response:
    headers = await _demo(c)
    _, token = await _visit(c, headers)
    return await _view(c, headers, c.seeded.session_id, token)


# the development disk

OBJECT = "org_alpha/prj_alpha_1/ses_x/media/000000.webm"


async def _signed(client: httpx.AsyncClient, method: str, key: str = OBJECT) -> str:
    disk = client._transport.app.state.local_storage  # type: ignore[attr-defined]
    if method == "PUT":
        return str(
            await disk.presign_put(
                key, content_type="video/webm", content_length=4, expires_in_sec=60
            )
        )
    return str(await disk.presign_get(key, expires_in_sec=60))


@sender
async def storage_put(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        return await client.put(await _signed(client, "PUT"), content=b"webm")


@sender
async def storage_put_unsigned(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        return await client.put(f"/api/v1/storage/{OBJECT}", content=b"webm")


@sender
async def storage_put_other(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        signed = await _signed(client, "PUT", "org_bravo/prj_bravo_1/ses_y/media/000000.webm")
        return await client.put(
            f"/api/v1/storage/{OBJECT}?{urlparse(signed).query}", content=b"webm"
        )


@sender
async def storage_put_production(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        signed = await _signed(client, "PUT")
    async with c.stack.variant(disk=True, environment="production") as client:
        return await client.put(signed, content=b"webm")


async def _stored(client: httpx.AsyncClient) -> None:
    disk = client._transport.app.state.local_storage  # type: ignore[attr-defined]
    await disk.put_object(OBJECT, b"webm", "video/webm")


@sender
async def storage_get(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        await _stored(client)
        return await client.get(await _signed(client, "GET"))


@sender
async def storage_get_unsigned(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        await _stored(client)
        return await client.get(f"/api/v1/storage/{OBJECT}")


@sender
async def storage_get_with_put(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        await _stored(client)
        return await client.get(await _signed(client, "PUT"))


@sender
async def storage_get_production(c: Ctx) -> httpx.Response:
    async with c.stack.variant(disk=True) as client:
        await _stored(client)
        signed = await _signed(client, "GET")
    async with c.stack.variant(disk=True, environment="production") as client:
        return await client.get(signed)


CASES = [(route, case) for route in ROUTES for case in route.cases]


@pytest.mark.parametrize(
    ("route", "case"), CASES, ids=[f"{r.method} {r.path}: {c.who}" for r, c in CASES]
)
async def test_every_other_route_answers_each_caller_as_the_matrix_says(
    stack: Stack, route: Route, case: Case
) -> None:
    ctx = Ctx(stack, await seed(stack))
    await ctx.ready()

    response = await SENDERS[case.send](ctx)

    assert answer(response) == case.expect, response.text
    assert response.request.method == route.method
    leaked = sorted(text for text in ctx.seeded.secrets if text in response.text)
    assert not leaked, f"the answer carries {leaked}"
    if not case.expect.allowed and case.send not in WRITES_WHEN_REFUSED:
        assert differing(ctx.before, await rows(stack.world.raw)) == []
        assert stack.email.sent == [] and stack.worker.wakes == 0
        assert stack.outbound == [], [str(r.url) for r in stack.outbound]


def test_every_case_has_a_sender_and_every_sender_a_case() -> None:
    named = {case.send for _, case in CASES}
    assert named == set(SENDERS)
    assert set(WRITES_WHEN_REFUSED) <= named
    assert len(CASES) >= 120
