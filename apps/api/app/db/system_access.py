"""
The only doors that are not tenant-scoped.

A few jobs have no tenant when they start: resolving an SDK key to its project, answering a CORS
preflight, a worker claiming the next ticket job, the abandoned-session sweeper, tenant purge. Each
gets a named purpose that grants exactly the collections and operations it needs and nothing else.
`Mongo.system("worker_claim")` returns a view limited to that grant; an unknown purpose, or an
operation outside the grant, raises TenancyViolation.

A grant also says how each operation must be addressed. Most doors are keyed: the filter has to match
the listed fields by exact string (`keyed("public_key")`), so the door answers "who owns this key?"
and cannot be turned into "list every project". Only the jobs whose whole point is to scan (the
worker queue, the sweeper, purge discovery, the integrity scan) are `ANY`.

What comes back is a plain document that carries `org_id` / `project_id`. The caller derives its
scope from that row (app/tenancy/scope.py) and does the rest of its work through scoped views.

docs/tenancy.md lists every purpose and why it exists, and tests/test_architecture.py fails if a
purpose is added without a row there, if code names a purpose that is not registered, or if a module
outside the allow-list opens one.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.collection import AsyncCollection

from . import guards
from .errors import TenancyViolation
from .scoped import (
    COMMENT_SYSTEM,
    MAX_TIME_MS,
    BaseCollection,
    Database,
    Doc,
    WriteResult,
    id_or_none,
    translate_errors,
)
from .specs import SPECS, TENANT_FIELDS, CollectionSpec

type Keys = tuple[str, ...]
# collection -> operation -> the filter keys that operation must match by exact string
type Grant = Mapping[str, Mapping[str, Keys]]

FIND_ONE: Final = "find_one"
FIND: Final = "find"
COUNT: Final = "count"
INSERT_ONE: Final = "insert_one"
UPDATE_ONE: Final = "update_one"
UPDATE_MANY: Final = "update_many"
FIND_ONE_AND_UPDATE: Final = "find_one_and_update"
DELETE_ONE: Final = "delete_one"
DELETE_MANY: Final = "delete_many"
OPERATIONS: Final = frozenset(
    {
        FIND_ONE,
        FIND,
        COUNT,
        INSERT_ONE,
        UPDATE_ONE,
        UPDATE_MANY,
        FIND_ONE_AND_UPDATE,
        DELETE_ONE,
        DELETE_MANY,
    }
)

# For jobs that scan by design: no particular key is required.
ANY: Final[Keys] = ()


def keyed(*keys: str) -> Keys:
    """The operation must match every one of these fields by exact, non-empty string."""
    if not keys:
        raise ValueError("keyed() needs at least one field; use ANY for an operation that scans")
    return keys


@dataclass(frozen=True, slots=True)
class Purpose:
    name: str
    reason: str
    grant: Grant


def _purpose(name: str, reason: str, **grant: Mapping[str, Keys]) -> Purpose:
    for coll, ops in grant.items():
        if coll not in SPECS:
            raise ValueError(f"purpose {name} grants unknown collection {coll}")
        unknown = set(ops) - OPERATIONS
        if unknown:
            raise ValueError(f"purpose {name} grants unknown operations {sorted(unknown)}")
    return Purpose(
        name,
        reason,
        MappingProxyType({c: MappingProxyType(dict(ops)) for c, ops in grant.items()}),
    )


PURPOSES: Final[dict[str, Purpose]] = {
    p.name: p
    for p in (
        _purpose(
            "cors_preflight",
            "A browser preflight carries no project key, so the only question is whether any project "
            "allows this Origin.",
            projects={FIND_ONE: keyed("allowed_origins")},
        ),
        _purpose(
            "sdk_key_lookup",
            "Resolve the public key on an SDK request to its project, and check the org is active. "
            "The project is looked up by the key row's own org and project ids, so a key can only "
            "ever resolve to the project it was issued for. A started session stamps the key's "
            "last use.",
            project_keys={FIND_ONE: keyed("public_key"), UPDATE_ONE: keyed("public_key")},
            projects={FIND_ONE: keyed("_id", "org_id")},
            orgs={FIND_ONE: keyed("_id")},
        ),
        _purpose(
            "membership_check",
            "Prove a dashboard user belongs to the org named in the URL before an OrgScope exists.",
            memberships={FIND_ONE: keyed("org_id", "user_id")},
            orgs={FIND_ONE: keyed("_id")},
        ),
        _purpose(
            "api_token_lookup",
            "Resolve a presented API token, by the hash of its secret, to the org, creator and scopes it "
            "was issued for before any scope exists, and stamp when it was last used.",
            api_tokens={FIND_ONE: keyed("token_hash"), UPDATE_ONE: keyed("token_hash")},
        ),
        _purpose(
            "share_lookup",
            "Resolve a presented share-link secret, by its hash, to the one session it was made for before any "
            "scope exists. The session is then read under its own scope, and only while the link is "
            "unexpired and not revoked.",
            share_links={FIND_ONE: keyed("token_hash")},
        ),
        _purpose(
            "my_memberships",
            "List the orgs the signed-in user belongs to; keyed by the verified user id.",
            memberships={FIND: keyed("user_id")},
            orgs={FIND_ONE: keyed("_id")},
        ),
        _purpose(
            "invite_lookup",
            "Find and atomically consume an invite by its token hash; the invitee has no org yet. "
            "The org row is read by the invite's own org id, to show its name on the invite page.",
            invites={
                FIND_ONE: keyed("token_hash"),
                FIND_ONE_AND_UPDATE: keyed("token_hash"),
            },
            orgs={FIND_ONE: keyed("_id")},
        ),
        _purpose(
            "provision_org",
            "Create a tenant. There is no scope until the org row exists.",
            orgs={INSERT_ONE: ANY},
        ),
        _purpose(
            "operator_orgs",
            "Operator CLI: list and look up organisations across tenants, and suspend, resume or "
            "start deleting one (`orgs.status` is the operator's alone; see specs.py system_only).",
            orgs={FIND: ANY, FIND_ONE: ANY, COUNT: ANY, UPDATE_ONE: keyed("_id")},
        ),
        _purpose(
            "worker_claim",
            "Ticket worker: claim the next session that needs a ticket, then work under its own scope.",
            sessions={FIND: ANY, FIND_ONE_AND_UPDATE: ANY, UPDATE_MANY: ANY},
        ),
        _purpose(
            "delivery_queue",
            "Integration worker: claim the next due delivery (or one whose lease expired), release "
            "leases on shutdown, and report queue depth. The job then runs under the row's own scope.",
            deliveries={FIND_ONE_AND_UPDATE: ANY, UPDATE_MANY: ANY, COUNT: ANY, FIND_ONE: ANY},
        ),
        _purpose(
            "email_queue",
            "Mail worker: claim the next due email job (or one whose lease expired), release leases on "
            "shutdown, and report queue depth. The job then runs under its own org's scope.",
            email_jobs={FIND_ONE_AND_UPDATE: ANY, UPDATE_MANY: ANY, COUNT: ANY, FIND_ONE: ANY},
        ),
        _purpose(
            "job_queue",
            "Worker: claim the next due job (finalise a recording, expire old sessions, purge a deleted "
            "org) or one whose lease expired, release leases on shutdown, and report queue depth. The "
            "job then runs under its own org's scope.",
            jobs={FIND_ONE_AND_UPDATE: ANY, UPDATE_MANY: ANY, COUNT: ANY, FIND_ONE: ANY},
        ),
        _purpose(
            "oauth_callback",
            "Finish an OAuth or app-install flow: the state names its org (and the project it started "
            "from), and is used once.",
            oauth_states={FIND_ONE: keyed("_id"), FIND_ONE_AND_UPDATE: keyed("_id")},
        ),
        _purpose(
            "github_app_webhook",
            "GitHub reports an installation was deleted or suspended: mark the connections using it.",
            connections={UPDATE_MANY: keyed("config.installation_id")},
        ),
        _purpose(
            "session_sweeper",
            "Mark sessions that never ended as abandoned once their deadline plus grace has passed, and "
            "queue the job that finalises their recording.",
            sessions={FIND: ANY, UPDATE_MANY: ANY},
            jobs={INSERT_ONE: ANY},
        ),
        _purpose(
            "session_budget",
            "Count the sessions started in the last day across every tenant, so the platform's daily "
            "ceiling on realtime spend holds whichever organisation asks for the next session.",
            sessions={COUNT: ANY},
        ),
        _purpose(
            "purge_discovery",
            "Find what the lifecycle jobs are for: the organisations and projects marked deleting (to purge "
            "their data) and the active organisations (to expire their old sessions), and queue each its job.",
            orgs={FIND: ANY},
            projects={FIND: ANY},
            jobs={INSERT_ONE: ANY},
        ),
        _purpose(
            "operator_projects",
            "Operator CLI `restore-project`: look up one project by its own ids and bring back one that is "
            "waiting to be purged.",
            projects={FIND_ONE: keyed("_id", "org_id"), UPDATE_ONE: keyed("_id", "org_id")},
        ),
        _purpose(
            "integrity_scan",
            "Operator CLI `verify`: read-only sweep for orphaned rows and mismatched tenant references.",
            orgs={FIND: ANY},
            projects={FIND: ANY},
            project_keys={FIND: ANY},
            sessions={FIND: ANY},
            memberships={FIND: ANY},
            invites={FIND: ANY},
            usage_counters={FIND: ANY},
            audit_events={FIND: ANY},
        ),
    )
}


class SystemCollection(BaseCollection):
    """
    A collection reached through a registered purpose. Secrets stay hidden and tenant fields stay
    fixed. Unlike a tenant's scope, a system purpose may change `system_only` fields such as
    `orgs.status`: that is the operator's lever, and a tenant cannot reach it.
    """

    def __init__(
        self,
        coll: AsyncCollection[Doc],
        spec: CollectionSpec,
        purpose: Purpose,
        session: AsyncClientSession | None,
    ):
        super().__init__(coll, spec, f"{COMMENT_SYSTEM}{purpose.name}", session)
        self._purpose = purpose
        self._ops = purpose.grant[spec.name]

    def _allow(self, op: str) -> Keys:
        try:
            return self._ops[op]
        except KeyError:
            raise TenancyViolation(
                f"purpose {self._purpose.name!r} may not {op} on {self.name}"
            ) from None

    def _read_filter(self, filter_: Mapping[str, Any], keys: Keys) -> Doc:
        query = guards.check_filter(filter_, secret_fields=self.spec.secret_fields)
        guards.check_keyed_all(query, keys)
        return query

    def _write_filter(self, filter_: Mapping[str, Any], keys: Keys) -> Doc:
        """A write always names what it changes: an empty filter would be 'every row'."""
        query = self._read_filter(filter_, keys)
        if not query:
            raise TenancyViolation(f"{self.name}: a write needs a filter")
        return query

    def _sort(self, sort: Sequence[tuple[str, int]] | None) -> list[tuple[str, int]] | None:
        return guards.check_sort(sort, secret_fields=self.spec.secret_fields)

    async def find_one(
        self,
        filter: Mapping[str, Any],
        *,
        projection: Mapping[str, Any] | None = None,
        sort: Sequence[tuple[str, int]] | None = None,
    ) -> Doc | None:
        query = self._read_filter(filter, self._allow(FIND_ONE))
        proj = guards.build_projection(projection, secret_fields=self.spec.secret_fields)
        with translate_errors(self.name):
            return await self._coll.find_one(
                query,
                proj,
                sort=self._sort(sort),
                max_time_ms=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )

    async def find(
        self,
        filter: Mapping[str, Any],
        *,
        limit: int,
        projection: Mapping[str, Any] | None = None,
        sort: Sequence[tuple[str, int]] | None = None,
    ) -> list[Doc]:
        query = self._read_filter(filter, self._allow(FIND))
        proj = guards.build_projection(projection, secret_fields=self.spec.secret_fields)
        n = guards.check_limit(limit)
        with translate_errors(self.name):
            cursor = self._coll.find(
                query,
                proj,
                sort=self._sort(sort),
                limit=n,
                max_time_ms=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
            return await cursor.to_list(length=n)

    async def count(self, filter: Mapping[str, Any]) -> int:
        query = self._read_filter(filter, self._allow(COUNT))
        with translate_errors(self.name):
            return await self._coll.count_documents(
                query, maxTimeMS=MAX_TIME_MS, comment=self._comment, session=self._session
            )

    async def insert_one(self, document: Mapping[str, Any]) -> None:
        self._allow(INSERT_ONE)
        doc = guards.check_insert(document, scope_fields=frozenset())
        with translate_errors(self.name):
            await self._coll.insert_one(doc, comment=self._comment, session=self._session)

    def _update(self, update: Mapping[str, Any]) -> Doc:
        if self.spec.append_only:
            raise TenancyViolation(f"{self.name} is append-only")
        return guards.check_update(
            update,
            protected=frozenset({"_id"}) | TENANT_FIELDS,
            immutable=self.spec.immutable,
            upsert=False,
        )

    async def update_one(self, filter: Mapping[str, Any], update: Mapping[str, Any]) -> WriteResult:
        query = self._write_filter(filter, self._allow(UPDATE_ONE))
        checked = self._update(update)
        with translate_errors(self.name):
            res = await self._coll.update_one(
                query, checked, comment=self._comment, session=self._session
            )
        return WriteResult(res.matched_count, res.modified_count, id_or_none(res.upserted_id))

    async def update_many(
        self, filter: Mapping[str, Any], update: Mapping[str, Any]
    ) -> WriteResult:
        query = self._write_filter(filter, self._allow(UPDATE_MANY))
        checked = self._update(update)
        with translate_errors(self.name):
            res = await self._coll.update_many(
                query, checked, comment=self._comment, session=self._session
            )
        return WriteResult(res.matched_count, res.modified_count)

    async def find_one_and_update(
        self,
        filter: Mapping[str, Any],
        update: Mapping[str, Any],
        *,
        sort: Sequence[tuple[str, int]] | None = None,
        after: bool = True,
        projection: Mapping[str, Any] | None = None,
    ) -> Doc | None:
        query = self._write_filter(filter, self._allow(FIND_ONE_AND_UPDATE))
        checked = self._update(update)
        proj = guards.build_projection(projection, secret_fields=self.spec.secret_fields)
        with translate_errors(self.name):
            return await self._coll.find_one_and_update(
                query,
                checked,
                projection=proj,
                sort=self._sort(sort),
                return_document=ReturnDocument.AFTER if after else ReturnDocument.BEFORE,
                maxTimeMS=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )

    async def delete_one(self, filter: Mapping[str, Any]) -> int:
        keys = self._allow(DELETE_ONE)
        if self.spec.append_only:
            raise TenancyViolation(f"{self.name} is append-only")
        query = self._write_filter(filter, keys)
        with translate_errors(self.name):
            res = await self._coll.delete_one(query, comment=self._comment, session=self._session)
        return res.deleted_count

    async def delete_many(self, filter: Mapping[str, Any]) -> int:
        keys = self._allow(DELETE_MANY)
        if self.spec.append_only:
            raise TenancyViolation(f"{self.name} is append-only")
        query = self._write_filter(filter, keys)
        with translate_errors(self.name):
            res = await self._coll.delete_many(query, comment=self._comment, session=self._session)
        return res.deleted_count


class SystemDb:
    """A view limited to one registered purpose. Build it with Mongo.system(name)."""

    def __init__(self, db: Database, purpose: Purpose, session: AsyncClientSession | None):
        self._db = db
        self._purpose = purpose
        self._session = session

    @property
    def purpose(self) -> Purpose:
        return self._purpose

    def coll(self, name: str) -> SystemCollection:
        if name not in self._purpose.grant:
            raise TenancyViolation(f"purpose {self._purpose.name!r} may not use {name}")
        return SystemCollection(self._db[name], SPECS[name], self._purpose, self._session)


def purpose_named(name: str) -> Purpose:
    try:
        return PURPOSES[name]
    except KeyError:
        raise TenancyViolation(f"unknown system purpose {name!r}") from None
