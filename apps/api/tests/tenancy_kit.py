"""
Valid documents for every collection, and a two-tenant world to attack.

Everything here is inserted through the raw driver, so the server's own validators judge these
builders too: a builder that drifts from the schema fails the first test that seeds with it.

The seeded credentials are real: tokens have the shape the API issues (`dbt_…`, `ivt_…`, `sst_…`, a
`pk_…` public key), and the owners' password is hashed at production cost. A test can therefore present
them over HTTP exactly as a browser or the SDK would, and "the wrong token" is a token of the right shape
that is merely not the stored one.
"""

import asyncio
import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any

from app.db import Mongo
from app.tenancy import passwords, tokens

# Far in the future on purpose. `auth_tokens` and `usage_counters` have TTL indexes that delete a row at its
# `expires_at` by the database server's real clock, so any date a test stores, or computes from a
# `ManualClock`, has to be later than every real day the tests will run on. A date in the past would let the
# server reap seeded rows in the middle of a test, once a minute, at random.
NOW = datetime(2040, 1, 15, 12, 0, tzinfo=UTC)

# Shape only: the migration's validator checks the format, not that the hash verifies anything.
VALID_SCRYPT = "scrypt$16384$8$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g"
# What every seeded user's password is. It satisfies the password policy.
PASSWORD = "seeded user password"

type Doc = dict[str, Any]


class ManualClock:
    """A clock that moves only when a test moves it. Satisfies `app.state.Clock`."""

    def __init__(self, start: datetime = NOW) -> None:
        if start.tzinfo is None:
            raise ValueError("a clock needs a timezone-aware time")
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, **delta: float) -> datetime:
        """`clock.advance(minutes=5)`: any `timedelta` argument. Returns the new time."""
        self._now += timedelta(**delta)
        return self._now

    def set(self, when: datetime) -> None:
        if when.tzinfo is None:
            raise ValueError("a clock needs a timezone-aware time")
        self._now = when


@dataclass(frozen=True)
class FakeOrg:
    """Stands in for app.tenancy.scope.OrgScope in data-layer tests."""

    org_id: str


@dataclass(frozen=True)
class FakeProject:
    org_id: str
    project_id: str


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def slug_of(ident: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", ident.lower()).strip("-")[:40].strip("-")
    return slug.ljust(3, "x")


def hour_bucket(when: datetime) -> str:
    """The `usage_counters.bucket` of an hourly counter (docs/tenancy.md, "Quotas and abuse limits")."""
    return when.astimezone(UTC).strftime("%Y%m%d%H")


def month_bucket(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y%m")


def session_token(session_id: str) -> str:
    """
    The seeded session's token: well-formed (`sst_` and 43 URL-safe characters) and derived from the id, so a
    test can present it without the kit having to remember a random value.
    """
    digest = hashlib.sha256(session_id.encode()).digest()
    return "sst_" + base64.urlsafe_b64encode(digest).decode().rstrip("=")


@cache
def password_hash() -> str:
    """
    The scrypt hash of `PASSWORD` at production cost (about 100 ms), made once per process. It blocks, so
    async code calls it as `await asyncio.to_thread(password_hash)`.
    """
    return passwords._hash_sync(PASSWORD)


# The collections whose rows carry an `org_id`, i.e. everything an org owns besides its own `orgs` row.
TENANT_COLLECTIONS = (
    "memberships",
    "projects",
    "invites",
    "audit_events",
    "project_keys",
    "sessions",
    "usage_counters",
)


async def snapshot(raw: Any, org_id: str) -> dict[str, list[Doc]]:
    """Everything one org owns, read with the raw driver, in a comparable order."""
    out: dict[str, list[Doc]] = {"orgs": await raw["orgs"].find({"_id": org_id}).to_list(None)}
    for name in TENANT_COLLECTIONS:
        rows = await raw[name].find({"org_id": org_id}).to_list(None)
        out[name] = sorted(rows, key=lambda row: row["_id"])
    return out


async def database_snapshot(raw: Any) -> dict[str, list[Doc]]:
    """
    Every row of every collection (except the migration ledger), sorted by `_id`. "A rejected request changed
    nothing" is `await database_snapshot(raw) == before`, and it covers rows no one thought to look at.
    """
    out: dict[str, list[Doc]] = {}
    for name in sorted(await raw.list_collection_names()):
        if name != "schema_migrations":
            out[name] = sorted(await raw[name].find({}).to_list(None), key=lambda row: row["_id"])
    return out


def org_doc(org_id: str, **over: Any) -> Doc:
    return {
        "_id": org_id,
        "name": f"Org {org_id}",
        "slug": slug_of(org_id),
        "status": "active",
        "created_at": NOW,
        **over,
    }


def user_doc(user_id: str, email: str, **over: Any) -> Doc:
    return {
        "_id": user_id,
        "email": email,
        "email_lc": email.lower(),
        "password_hash": VALID_SCRYPT,
        "status": "active",
        "created_at": NOW,
        **over,
    }


def auth_token_doc(token: str, user_id: str, **over: Any) -> Doc:
    return {
        "_id": sha(token),
        "user_id": user_id,
        "kind": "dashboard",
        "created_at": NOW,
        "expires_at": NOW + timedelta(days=7),
        **over,
    }


def membership_doc(org_id: str, user_id: str, role: str = "member", **over: Any) -> Doc:
    return {
        "_id": f"mem_{org_id}_{user_id}"[:64],
        "org_id": org_id,
        "user_id": user_id,
        "role": role,
        "created_at": NOW,
        **over,
    }


def invite_doc(org_id: str, email: str, token: str, role: str = "member", **over: Any) -> Doc:
    return {
        "_id": f"inv_{secrets.token_hex(6)}",
        "org_id": org_id,
        "email_lc": email.lower(),
        "role": role,
        "token_hash": sha(token),
        "status": "pending",
        "created_at": NOW,
        "expires_at": NOW + timedelta(days=7),
        **over,
    }


def project_doc(org_id: str, project_id: str, **over: Any) -> Doc:
    return {
        "_id": project_id,
        "org_id": org_id,
        "name": f"Project {project_id}",
        "slug": slug_of(project_id),
        "status": "active",
        "allowed_origins": ["https://app.example.com"],
        "review_required": False,
        "created_at": NOW,
        **over,
    }


def key_doc(org_id: str, project_id: str, public_key: str, **over: Any) -> Doc:
    return {
        "_id": f"key_{secrets.token_hex(6)}",
        "org_id": org_id,
        "project_id": project_id,
        "public_key": public_key,
        "status": "active",
        "created_at": NOW,
        **over,
    }


def session_doc(org_id: str, project_id: str, session_id: str, **over: Any) -> Doc:
    return {
        "_id": session_id,
        "org_id": org_id,
        "project_id": project_id,
        "prefix": f"{org_id}/{project_id}/{session_id}",
        "session_token_hash": tokens.hash_token(session_token(session_id)),
        "status": "active",
        "started_at": NOW,
        "deadline_at": NOW + timedelta(seconds=180),
        **over,
    }


def usage_id(project_id: str, kind: str, bucket: str, subject: str) -> str:
    return f"{project_id}:{kind}:{bucket}:{subject}"


def usage_doc(
    org_id: str,
    project_id: str,
    kind: str = "session_hour",
    bucket: str | None = None,
    subject: str = "",
    count: int = 1,
    **over: Any,
) -> Doc:
    bucket = hour_bucket(NOW) if bucket is None else bucket
    return {
        "_id": usage_id(project_id, kind, bucket, subject),
        "org_id": org_id,
        "project_id": project_id,
        "kind": kind,
        "bucket": bucket,
        "subject": subject,
        "count": count,
        "expires_at": NOW + timedelta(hours=2),
        **over,
    }


def audit_doc(org_id: str, action: str = "project.created", **over: Any) -> Doc:
    return {
        "_id": f"aud_{secrets.token_hex(8)}",
        "org_id": org_id,
        "actor": {"type": "user", "id": "usr_someone"},
        "action": action,
        "at": NOW,
        **over,
    }


@dataclass(frozen=True)
class Tenant:
    """One seeded organisation: two projects, an owner, keys, sessions and the usual satellites."""

    name: str
    org_id: str
    project_id: str
    project2_id: str
    public_key: str
    public_key2: str
    origin: str  # the only origin project_id allows; every tenant's is different
    origin2: str  # the only origin project2_id allows
    user_id: str  # the owner
    email: str  # the owner's; the password is PASSWORD
    token: str  # a dashboard bearer token for the owner
    invite_token: str  # a pending invite (role member) to new@<name>.example
    session_ids: tuple[str, ...]  # all in project_id: active, ended, ended
    session2_id: str  # active, in project2_id

    @property
    def org(self) -> FakeOrg:
        return FakeOrg(self.org_id)

    @property
    def project(self) -> FakeProject:
        return FakeProject(self.org_id, self.project_id)

    @property
    def project2(self) -> FakeProject:
        return FakeProject(self.org_id, self.project2_id)


async def seed_tenant(raw: Any, name: str) -> Tenant:
    """Insert one tenant through the raw driver. `raw` is the AsyncDatabase for the test database."""
    t = Tenant(
        name=name,
        org_id=f"org_{name}",
        project_id=f"prj_{name}_1",
        project2_id=f"prj_{name}_2",
        public_key=tokens.new_public_key(),
        public_key2=tokens.new_public_key(),
        origin=f"https://app.{name}.example",
        origin2=f"https://staging.{name}.example",
        user_id=f"usr_{name}",
        email=f"owner@{name}.example",
        token=tokens.new_token(tokens.DASHBOARD),
        invite_token=tokens.new_token(tokens.INVITE),
        session_ids=tuple(f"ses_{name}_{i}" for i in range(3)),
        session2_id=f"ses_{name}_p2",
    )
    hashed = await asyncio.to_thread(password_hash)
    statuses = ("active", "ended", "ended")
    # One insert per collection, sent together: each collection keeps its insertion order, and a test
    # pays one round trip instead of nine.
    await asyncio.gather(
        raw["orgs"].insert_one(org_doc(t.org_id)),
        raw["users"].insert_one(user_doc(t.user_id, t.email, password_hash=hashed)),
        raw["auth_tokens"].insert_one(auth_token_doc(t.token, t.user_id)),
        raw["memberships"].insert_one(membership_doc(t.org_id, t.user_id, "owner")),
        raw["invites"].insert_one(invite_doc(t.org_id, f"new@{name}.example", t.invite_token)),
        raw["projects"].insert_many(
            [
                project_doc(
                    t.org_id,
                    t.project_id,
                    allowed_origins=[t.origin],
                    sink={"kind": "webhook", "options": {}, "secret_enc": f"v1:secret-of-{name}"},
                ),
                project_doc(t.org_id, t.project2_id, allowed_origins=[t.origin2]),
            ]
        ),
        raw["project_keys"].insert_many(
            [
                key_doc(t.org_id, t.project_id, t.public_key),
                key_doc(t.org_id, t.project2_id, t.public_key2),
            ]
        ),
        raw["sessions"].insert_many(
            [
                session_doc(
                    t.org_id,
                    t.project_id,
                    sid,
                    status=status,
                    ended_at=NOW if status == "ended" else None,
                    ticket_status="pending" if status == "ended" else None,
                )
                for sid, status in zip(t.session_ids, statuses, strict=True)
            ]
            + [session_doc(t.org_id, t.project2_id, t.session2_id)]
        ),
        raw["usage_counters"].insert_one(usage_doc(t.org_id, t.project_id)),
        raw["audit_events"].insert_many(
            [
                audit_doc(t.org_id, "org.created"),
                audit_doc(t.org_id, "project.created", project_id=t.project_id),
            ]
        ),
    )
    return t


async def seed_two_tenants(raw: Any) -> tuple[Tenant, Tenant]:
    return await seed_tenant(raw, "alpha"), await seed_tenant(raw, "bravo")


@dataclass(frozen=True)
class Member:
    """A user added to a seeded tenant, already signed in."""

    org_id: str
    user_id: str
    email: str  # the password is PASSWORD
    role: str
    token: str  # a dashboard bearer token


async def add_member(raw: Any, tenant: Tenant, role: str, label: str | None = None) -> Member:
    """
    Add a user to `tenant` with `role` ("owner", "admin", "member" or "viewer"), with a membership and a live
    dashboard token. `label` (default: the role) shows up in the id and the email, so failures read well.
    """
    label = label or role
    member = Member(
        org_id=tenant.org_id,
        user_id=f"usr_{tenant.name}_{label}",
        email=f"{label}@{tenant.name}.example",
        role=role,
        token=tokens.new_token(tokens.DASHBOARD),
    )
    hashed = await asyncio.to_thread(password_hash)
    await raw["users"].insert_one(user_doc(member.user_id, member.email, password_hash=hashed))
    await raw["memberships"].insert_one(membership_doc(tenant.org_id, member.user_id, role))
    await raw["auth_tokens"].insert_one(auth_token_doc(member.token, member.user_id))
    return member


@dataclass
class World:
    """A migrated, emptied database holding two seeded tenants, plus the raw driver as ground truth."""

    mongo: Mongo
    raw: Any
    a: Tenant  # "alpha"
    b: Tenant  # "bravo"
