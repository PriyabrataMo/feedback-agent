"""
Who a request acts for, as a value the data layer accepts.

A scope says "this code may touch org X" (OrgScope) or "project Y of org X" (ProjectScope). Every
guarded view in app/db is built from one and puts its ids into every query, so holding a scope is the
only way to reach tenant rows. Which is why building one is a trust decision and happens in one place:
only modules under app/tenancy/ may call these constructors (tests/test_architecture.py checks), and
only after they have verified a credential: a dashboard token plus a membership, a public key plus an
allowed Origin, a session token, or a session row the worker just claimed. Everything else receives a
scope from them and passes it along.

Scopes only narrow. An OrgScope can become the ProjectScope of a project it owns (`narrow`, which checks
the project exists in that org). Nothing turns a ProjectScope back into an OrgScope, and neither becomes
a different org's scope.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Self

from ..db import Mongo, TenancyViolation, Tx
from .errors import NotFound
from .ids import is_id


def _require(value: object, what: str) -> str:
    if not is_id(value):
        raise TenancyViolation(f"{what} is not a valid id")
    return value


@dataclass(frozen=True, slots=True)
class OrgScope:
    org_id: str

    def __post_init__(self) -> None:
        _require(self.org_id, "org_id")

    @property
    def prefix(self) -> str:
        """Where this org's objects live in storage, without the trailing slash."""
        return self.org_id

    @classmethod
    def of_row(cls, row: Mapping[str, Any]) -> Self:
        return cls(_require(row.get("org_id"), "org_id"))


@dataclass(frozen=True, slots=True)
class ProjectScope:
    org_id: str
    project_id: str

    def __post_init__(self) -> None:
        _require(self.org_id, "org_id")
        _require(self.project_id, "project_id")

    @property
    def prefix(self) -> str:
        return f"{self.org_id}/{self.project_id}"

    def session_prefix(self, session_id: str) -> str:
        return f"{self.prefix}/{_require(session_id, 'session_id')}"

    @classmethod
    def of_row(cls, row: Mapping[str, Any]) -> Self:
        """For a row that carries both ids: a project key, a session, a project."""
        return cls(
            _require(row.get("org_id"), "org_id"), _require(row.get("project_id"), "project_id")
        )


async def narrow(views: Mongo | Tx, scope: OrgScope, project_id: object) -> ProjectScope:
    """
    The scope of one project of this org. A project id that is malformed, unknown, another org's, or being
    deleted (app/tenancy/project_deletion.py) gets the same NotFound, so a caller cannot tell "not yours" from
    "not there".
    """
    if not is_id(project_id):
        raise NotFound()
    found = (
        await views.org(scope)
        .coll("projects")
        .find_one({"_id": project_id, "status": {"$ne": "deleting"}}, projection={"_id": 1})
    )
    if found is None:
        raise NotFound()
    return ProjectScope(scope.org_id, project_id)
