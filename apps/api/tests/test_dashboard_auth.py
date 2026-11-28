"""
`authenticate` and `org_access` (app/tenancy/dashboard_auth.py) read what they need together, not one after another:
once the token is known, the user, the membership and the org row for the URL's org are one round trip.
These tests hold that to the rules it must keep: the same answers as before, and rows read for one org are never used for another.
"""

import pytest
from mongo_spy import CommandSpy
from tenancy_kit import World

from app.state import Services
from app.tenancy.dashboard_auth import authenticate, org_access
from app.tenancy.errors import NotFound, Unauthenticated


def _reads(spy: CommandSpy) -> list[tuple[str, str | None]]:
    return sorted((e.command, e.collection) for e in spy.events if e.command == "find")


async def test_authenticate_reads_the_urls_org_together_with_the_user(
    services: Services, world: World, spy: CommandSpy
):
    actor = await authenticate(services, f"Bearer {world.a.token}", world.a.org_id)
    assert actor.user_id == world.a.user_id
    assert actor.rows is not None and actor.rows.org_id == world.a.org_id
    assert actor.rows.membership is not None and actor.rows.membership["user_id"] == world.a.user_id
    assert actor.rows.org is not None and actor.rows.org["_id"] == world.a.org_id
    # The token, the user, the membership and the org: no read is added by also asking for the org.
    assert _reads(spy) == [
        ("find", "auth_tokens"),
        ("find", "memberships"),
        ("find", "orgs"),
        ("find", "users"),
    ]

    spy.reset()
    access = await org_access(services, actor, world.a.org_id, "viewer")
    assert access.scope.org_id == world.a.org_id
    assert _reads(spy) == []  # the rows were already there


async def test_without_an_org_in_the_url_org_access_reads_both_rows_itself(
    services: Services, world: World, spy: CommandSpy
):
    actor = await authenticate(services, f"Bearer {world.a.token}")
    assert actor.rows is None
    spy.reset()
    access = await org_access(services, actor, world.a.org_id, "viewer")
    assert access.role == "owner"
    assert _reads(spy) == [("find", "memberships"), ("find", "orgs")]


async def test_rows_read_for_one_org_are_never_used_for_another(services: Services, world: World):
    actor = await authenticate(services, f"Bearer {world.a.token}", world.a.org_id)
    assert (await org_access(services, actor, world.a.org_id)).scope.org_id == world.a.org_id
    # The same actor, asking about an org they are not in: read afresh, so the answer is the stranger's.
    with pytest.raises(NotFound):
        await org_access(services, actor, world.b.org_id)


async def test_a_stranger_gets_the_same_answer_with_or_without_the_rows(
    services: Services, world: World
):
    asked = await authenticate(services, f"Bearer {world.a.token}", world.b.org_id)
    assert asked.rows is not None and asked.rows.membership is None
    with pytest.raises(NotFound):
        await org_access(services, asked, world.b.org_id)
    unasked = await authenticate(services, f"Bearer {world.a.token}")
    with pytest.raises(NotFound):
        await org_access(services, unasked, world.b.org_id)


async def test_an_unknown_or_malformed_org_reads_no_rows(services: Services, world: World):
    for org_id in ("org_missing", "not an id", "", None, 7):
        actor = await authenticate(services, f"Bearer {world.a.token}", org_id)
        assert actor.user_id == world.a.user_id
        if org_id == "org_missing":
            assert actor.rows is not None and actor.rows.membership is None
        else:
            assert actor.rows is None
        with pytest.raises(NotFound):
            await org_access(services, actor, org_id)


async def test_a_bad_token_is_refused_before_any_org_is_read(
    services: Services, world: World, spy: CommandSpy
):
    for header in (None, "Bearer nope", f"Bearer dbt_{'x' * 43}"):
        spy.reset()
        with pytest.raises(Unauthenticated):
            await authenticate(services, header, world.a.org_id)
        assert ("find", "memberships") not in _reads(spy)
        assert ("find", "orgs") not in _reads(spy)
