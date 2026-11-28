"""
The seed data and the clock every other test builds on. If they were wrong (a token the real code would
turn away, a clock that drifted, a collection nobody seeded) the tests on top would pass or fail for the
wrong reason, and an attack test over an empty collection proves nothing.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from tenancy_kit import (
    NOW,
    PASSWORD,
    TENANT_COLLECTIONS,
    ManualClock,
    World,
    add_member,
    database_snapshot,
    hour_bucket,
    month_bucket,
    password_hash,
    session_token,
    sha,
    snapshot,
    usage_doc,
)

from app.tenancy import tokens
from app.tenancy.passwords import PasswordHasher

# --- time -----------------------------------------------------------------------------------------


def test_now_is_far_enough_ahead_for_ttl_indexes_to_leave_seeded_rows_alone() -> None:
    # Expiring collections (auth_tokens, usage_counters) delete rows by the server's real clock, so a
    # seeded expiry that has already passed could be reaped in the middle of a test. When this fails,
    # move NOW in tenancy_kit.py later; do not loosen the check.
    assert NOW > datetime.now(UTC) + timedelta(days=365), (
        "tenancy_kit.NOW is about to be in the past"
    )


def test_the_clock_starts_at_now_and_moves_only_when_told() -> None:
    clock = ManualClock()
    assert clock.now() == NOW
    assert clock.now() == NOW  # reading does not move it
    assert clock.advance(minutes=5) == NOW + timedelta(minutes=5)
    assert clock.advance(hours=1, seconds=30) == NOW + timedelta(hours=1, minutes=5, seconds=30)
    assert clock.now() == NOW + timedelta(hours=1, minutes=5, seconds=30)
    later = NOW + timedelta(days=2)
    clock.set(later)
    assert clock.now() == later


def test_the_clock_refuses_a_time_without_a_timezone() -> None:
    naive = datetime(2040, 1, 15, 12, 0)
    with pytest.raises(ValueError, match="timezone"):
        ManualClock(naive)
    clock = ManualClock()
    with pytest.raises(ValueError, match="timezone"):
        clock.set(naive)
    assert clock.now() == NOW  # the refused call changed nothing
    ManualClock(naive.replace(tzinfo=UTC))  # the same time with a zone is fine


def test_buckets_are_utc_whatever_zone_the_time_is_given_in() -> None:
    assert hour_bucket(NOW) == "2040011512"
    assert month_bucket(NOW) == "204001"
    # 23:30 at UTC-5 on the 15th is 04:30 on the 16th in UTC.
    evening = datetime(2040, 1, 15, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert hour_bucket(evening) == "2040011604"
    assert (
        month_bucket(datetime(2040, 1, 31, 23, 0, tzinfo=timezone(timedelta(hours=-5)))) == "204002"
    )


# --- credentials ----------------------------------------------------------------------------------


def test_seeded_session_tokens_are_well_formed_stable_and_distinct() -> None:
    first, second = session_token("ses_alpha_0"), session_token("ses_alpha_1")
    assert tokens.well_formed(tokens.SESSION, first)
    assert first == session_token("ses_alpha_0")
    assert first != second
    assert not tokens.well_formed(tokens.DASHBOARD, first)  # the kind is part of the shape


async def test_every_seeded_credential_is_one_the_real_code_would_accept(world: World) -> None:
    for tenant in (world.a, world.b):
        assert tokens.well_formed(tokens.DASHBOARD, tenant.token)
        assert tokens.well_formed(tokens.INVITE, tenant.invite_token)
        assert tokens.public_key_well_formed(tenant.public_key)
        assert tokens.public_key_well_formed(tenant.public_key2)
        for session_id in (*tenant.session_ids, tenant.session2_id):
            assert tokens.well_formed(tokens.SESSION, session_token(session_id))
        # And the shapes are told apart: a dashboard token is not an invite, a key is not a token.
        assert not tokens.well_formed(tokens.INVITE, tenant.token)
        assert not tokens.well_formed(tokens.DASHBOARD, tenant.public_key)


async def test_the_database_stores_the_hash_of_each_credential_the_tenant_carries(
    world: World,
) -> None:
    raw = world.raw
    for tenant in (world.a, world.b):
        auth = await raw["auth_tokens"].find_one({"_id": sha(tenant.token)})
        assert auth is not None and auth["user_id"] == tenant.user_id
        invite = await raw["invites"].find_one({"token_hash": sha(tenant.invite_token)})
        assert invite is not None and invite["org_id"] == tenant.org_id
        for key, project in (
            (tenant.public_key, tenant.project_id),
            (tenant.public_key2, tenant.project2_id),
        ):
            row = await raw["project_keys"].find_one({"public_key": key})
            assert row is not None and (row["org_id"], row["project_id"]) == (
                tenant.org_id,
                project,
            )
        for session_id in (*tenant.session_ids, tenant.session2_id):
            session = await raw["sessions"].find_one({"_id": session_id})
            assert session is not None
            assert session["session_token_hash"] == sha(session_token(session_id))
        # The raw token itself is never stored (the same lookup by the plain value finds nothing).
        assert await raw["auth_tokens"].find_one({"_id": tenant.token}) is None
        assert await raw["invites"].find_one({"token_hash": tenant.invite_token}) is None


async def test_no_credential_is_shared_between_tenants_or_within_one(world: World) -> None:
    a, b = world.a, world.b
    credentials = [
        credential
        for tenant in (a, b)
        for credential in (
            tenant.token,
            tenant.invite_token,
            tenant.public_key,
            tenant.public_key2,
            *(session_token(s) for s in (*tenant.session_ids, tenant.session2_id)),
        )
    ]
    assert len(set(credentials)) == len(credentials) == 2 * 8
    assert a.origin != b.origin and a.origin2 != b.origin2 and a.origin != a.origin2


async def test_the_seeded_password_is_a_real_hash_of_the_documented_password(world: World) -> None:
    hasher = PasswordHasher()
    for tenant in (world.a, world.b):
        stored = (await world.raw["users"].find_one({"_id": tenant.user_id}))["password_hash"]
        assert stored.startswith("scrypt$")
        assert await hasher.verify(PASSWORD, stored)
        assert not await hasher.verify(PASSWORD + "x", stored)
    assert password_hash() is password_hash()  # computed once per process: it costs about 100 ms


# --- what is seeded -------------------------------------------------------------------------------


async def test_both_tenants_have_rows_in_every_tenant_collection(world: World) -> None:
    # A cross-tenant attack test over an empty collection would pass for no reason.
    for tenant in (world.a, world.b):
        owned = await snapshot(world.raw, tenant.org_id)
        for name in TENANT_COLLECTIONS:
            assert owned[name], f"{tenant.name} has no {name}"
            assert all(row["org_id"] == tenant.org_id for row in owned[name])
        assert len(owned["orgs"]) == 1
    for name in (
        "users",
        "auth_tokens",
    ):  # identity rows are not tenant-owned but are seeded per tenant
        assert await world.raw[name].count_documents({}) == 2


async def test_the_two_tenants_own_disjoint_rows(world: World) -> None:
    mine, theirs = (
        await snapshot(world.raw, world.a.org_id),
        await snapshot(world.raw, world.b.org_id),
    )
    for name in mine:
        assert {row["_id"] for row in mine[name]}.isdisjoint({row["_id"] for row in theirs[name]})
    total = sum(len(rows) for rows in mine.values()) + sum(len(rows) for rows in theirs.values())
    stored = 0
    for name in ("orgs", *TENANT_COLLECTIONS):
        stored += await world.raw[name].count_documents({})
    assert total == stored  # nothing in those collections belongs to neither


async def test_add_member_creates_a_signed_in_user_with_the_given_role(world: World) -> None:
    admin = await add_member(world.raw, world.a, "admin")
    second = await add_member(world.raw, world.a, "admin", "second")
    viewer = await add_member(world.raw, world.b, "viewer")
    assert len({admin.user_id, second.user_id, viewer.user_id}) == 3
    assert len({admin.token, second.token, viewer.token}) == 3
    for member, org_id, role in (
        (admin, world.a.org_id, "admin"),
        (second, world.a.org_id, "admin"),
        (viewer, world.b.org_id, "viewer"),
    ):
        membership = await world.raw["memberships"].find_one({"user_id": member.user_id})
        assert membership is not None
        assert (membership["org_id"], membership["role"]) == (org_id, role)
        assert (member.org_id, member.role) == (org_id, role)
        assert tokens.well_formed(tokens.DASHBOARD, member.token)
        auth = await world.raw["auth_tokens"].find_one({"_id": sha(member.token)})
        assert auth is not None and auth["user_id"] == member.user_id


# --- snapshots ------------------------------------------------------------------------------------


async def test_a_database_snapshot_notices_a_change_anywhere_and_ignores_the_ledger(
    world: World,
) -> None:
    before = await database_snapshot(world.raw)
    assert "schema_migrations" not in before
    assert await database_snapshot(world.raw) == before  # reading changes nothing

    await world.raw["usage_counters"].insert_one(usage_doc(world.b.org_id, world.b.project2_id))
    assert await database_snapshot(world.raw) != before

    await world.raw["usage_counters"].delete_one({"project_id": world.b.project2_id})
    assert await database_snapshot(world.raw) == before
