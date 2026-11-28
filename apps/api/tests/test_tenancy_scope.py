"""Scopes: validated values that can only narrow, and the one checked way down from org to project."""

import dataclasses

import pytest
from tenancy_kit import seed_two_tenants

from app.db import Mongo, TenancyViolation
from app.tenancy import NotFound, OrgScope, ProjectScope, narrow

BAD_IDS = [
    "",
    "a/b",
    "a b",
    "$ne",
    "x" * 65,
    "ab\n",
    "-ab",
    ".",
    "..",
    None,
    5,
    b"org_1",
    {"$ne": 1},
]


# --- construction ----------------------------------------------------------------------------------


def test_scopes_hold_valid_ids():
    org = OrgScope("org_1")
    project = ProjectScope("org_1", "prj_1")
    assert (org.org_id, org.prefix) == ("org_1", "org_1")
    assert (project.org_id, project.project_id, project.prefix) == ("org_1", "prj_1", "org_1/prj_1")
    assert project.session_prefix("ses_1") == "org_1/prj_1/ses_1"


@pytest.mark.parametrize("bad", BAD_IDS)
def test_a_scope_refuses_an_id_that_is_not_a_plain_safe_string(bad):
    assert OrgScope("org_1")  # positive control
    with pytest.raises(TenancyViolation):
        OrgScope(bad)
    with pytest.raises(TenancyViolation):
        ProjectScope(bad, "prj_1")
    with pytest.raises(TenancyViolation):
        ProjectScope("org_1", bad)
    with pytest.raises(TenancyViolation):
        ProjectScope("org_1", "prj_1").session_prefix(bad)


def test_scopes_cannot_be_changed_after_they_are_made():
    org, project = OrgScope("org_1"), ProjectScope("org_1", "prj_1")
    with pytest.raises(dataclasses.FrozenInstanceError):
        org.org_id = "org_2"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        project.project_id = "prj_2"  # type: ignore[misc]
    # No back door through __dict__ either.
    assert not hasattr(org, "__dict__")
    assert not hasattr(project, "__dict__")


def test_scopes_compare_and_hash_by_value():
    assert OrgScope("org_1") == OrgScope("org_1")
    assert OrgScope("org_1") != OrgScope("org_2")
    assert ProjectScope("org_1", "prj_1") == ProjectScope("org_1", "prj_1")
    assert ProjectScope("org_1", "prj_1") != ProjectScope("org_2", "prj_1")
    assert len({ProjectScope("org_1", "prj_1"), ProjectScope("org_1", "prj_1")}) == 1


def test_a_project_scope_has_no_way_back_to_its_org():
    """Scopes only narrow: nothing on a ProjectScope yields an OrgScope."""
    project = ProjectScope("org_1", "prj_1")
    public = {name for name in dir(project) if not name.startswith("_")}
    assert public == {"org_id", "project_id", "prefix", "session_prefix", "of_row"}


# --- of_row ----------------------------------------------------------------------------------------


def test_scopes_are_read_from_a_row_that_carries_the_ids():
    row = {"_id": "ses_9", "org_id": "org_1", "project_id": "prj_1", "status": "ended", "extra": 1}
    assert OrgScope.of_row(row) == OrgScope("org_1")
    assert ProjectScope.of_row(row) == ProjectScope("org_1", "prj_1")


@pytest.mark.parametrize(
    "row",
    [
        {},
        {"project_id": "prj_1"},
        {"org_id": None, "project_id": "prj_1"},
        {"org_id": "org/1", "project_id": "prj_1"},
        {"org_id": "org_1"},
        {"org_id": "org_1", "project_id": "../prj_1"},
        {"org_id": {"$ne": ""}, "project_id": "prj_1"},
    ],
)
def test_a_row_without_valid_ids_makes_no_project_scope(row):
    with pytest.raises(TenancyViolation):
        ProjectScope.of_row(row)


def test_a_row_without_an_org_makes_no_org_scope():
    for row in ({}, {"org_id": ""}, {"org_id": "a b"}, {"org_id": None}):
        with pytest.raises(TenancyViolation):
            OrgScope.of_row(row)


# --- narrow: the checked way from an org to one of its projects ------------------------------------


async def test_an_org_narrows_to_its_own_project(db: Mongo, raw):
    alpha, _ = await seed_two_tenants(raw)
    scope = await narrow(db, OrgScope(alpha.org_id), alpha.project_id)
    assert scope == ProjectScope(alpha.org_id, alpha.project_id)
    assert await narrow(db, OrgScope(alpha.org_id), alpha.project2_id) == ProjectScope(
        alpha.org_id, alpha.project2_id
    )


async def test_foreign_unknown_and_malformed_projects_are_indistinguishable(db: Mongo, raw):
    alpha, bravo = await seed_two_tenants(raw)
    org = OrgScope(alpha.org_id)
    assert await narrow(
        db, org, alpha.project_id
    )  # positive control: the lookup does find a real project

    outcomes = set()
    for project_id in [bravo.project_id, bravo.project2_id, "prj_nope", *BAD_IDS]:
        with pytest.raises(NotFound) as raised:
            await narrow(db, org, project_id)
        outcomes.add((type(raised.value), raised.value.code, raised.value.status))
    assert outcomes == {(NotFound, "not_found", 404)}


async def test_the_other_org_sees_the_same_project_as_foreign(db: Mongo, raw):
    alpha, bravo = await seed_two_tenants(raw)
    with pytest.raises(NotFound):
        await narrow(db, OrgScope(bravo.org_id), alpha.project_id)
    assert await narrow(db, OrgScope(bravo.org_id), bravo.project_id)


async def test_narrow_works_inside_a_transaction(db: Mongo, raw):
    alpha, bravo = await seed_two_tenants(raw)

    async def inside(tx):
        mine = await narrow(tx, OrgScope(alpha.org_id), alpha.project_id)
        with pytest.raises(NotFound):
            await narrow(tx, OrgScope(alpha.org_id), bravo.project_id)
        return mine

    assert await db.transaction(inside) == ProjectScope(alpha.org_id, alpha.project_id)
