"""
Guarded views over MongoDB: the only way application code reaches tenant data.

A view is built from a scope that a verified principal produced (app/tenancy/scope.py), and it
injects that scope into every filter, insert and pipeline itself. Callers never write `org_id` or
`project_id`; naming one is rejected. That turns "remember to filter by tenant" (a convention that
fails the first time someone forgets) into "there is no way to forget" (a property of the types).

  OrgDb        everything owned by one org (and, read/update/delete only, its projects' rows)
  ProjectDb    one project's rows, plus that project's slice of the audit log
  IdentityDb   users and login tokens: keyed lookups only, no scans
  (SystemDb    cross-tenant doors for background jobs and the front door: system_access.py)

Every command carries a `comment` naming its scope. MongoDB records it in the log and profiler, and
test_every_command_carries_a_scope_tag (tests/test_db_scoped.py) reads it off the wire to prove no
command reached a tenant collection without it. Every read also carries a server-side time limit
(`MAX_TIME_MS`); MongoDB has no such limit for updates and deletes.
"""

import re
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal, Protocol

from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import AutoReconnect, DuplicateKeyError, ExecutionTimeout, WriteError

from . import guards
from .errors import DuplicateKey, SchemaViolation, TenancyViolation, Unavailable
from .specs import ID_RE, SPECS, TENANT_FIELDS, CollectionSpec, Kind

type Doc = dict[str, Any]
type Database = AsyncDatabase[Doc]

# Server-side time limit for reads, so one tenant's pathological query cannot hold a connection.
MAX_TIME_MS: Final = 5000

COMMENT_TENANT: Final = "t="
COMMENT_SYSTEM: Final = "sys:"
COMMENT_IDENTITY: Final = "idn"
COMMENT_INTERNAL: Final = "int"

# MongoDB's label for a failure that a whole transaction can simply be re-run after.
TRANSIENT: Final = "TransientTransactionError"

_DUP_INDEX = re.compile(r"index: (\S+) dup key")


class OrgScopeLike(Protocol):
    @property
    def org_id(self) -> str: ...


class ProjectScopeLike(Protocol):
    @property
    def org_id(self) -> str: ...

    @property
    def project_id(self) -> str: ...


@dataclass(frozen=True, slots=True)
class WriteResult:
    matched: int
    modified: int
    upserted_id: str | None = None


@dataclass(frozen=True, slots=True)
class Contains:
    """A list's search box: rows where any of `fields` contains `text`, ignoring case (guards.contains_clause)."""

    text: str
    fields: tuple[str, ...]


def check_id(value: object, what: str) -> str:
    """Scope ids come from verified principals, but an id that is not a plain safe string is still refused."""
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise TenancyViolation(f"{what} is not a valid id")
    return value


@contextmanager
def translate_errors(collection: str) -> Iterator[None]:
    """
    Turn PyMongo's errors into the data layer's own, so nothing outside app/db imports pymongo.
    The server's duplicate-key and validation errors echo the document, so they are re-raised
    without the original chained: row contents never reach a log line.
    """
    try:
        yield
    except DuplicateKeyError as exc:
        match = _DUP_INDEX.search(str(exc))
        raise DuplicateKey(collection, match.group(1) if match else None) from None
    except WriteError as exc:
        if exc.code == 121:  # DocumentValidationFailure
            raise SchemaViolation(collection) from None
        raise
    except AutoReconnect as exc:  # includes ServerSelectionTimeoutError and NetworkTimeout
        if exc.has_error_label(TRANSIENT):
            raise  # inside a transaction: Mongo.transaction() re-runs it, so leave it intact
        raise Unavailable(f"MongoDB is unavailable ({type(exc).__name__})") from exc
    except ExecutionTimeout as exc:
        raise Unavailable("MongoDB query exceeded its time limit") from exc


class BaseCollection:
    """What every guarded collection shares: the driver collection, a comment tag, a transaction."""

    def __init__(
        self,
        coll: AsyncCollection[Doc],
        spec: CollectionSpec,
        comment: str,
        session: AsyncClientSession | None,
    ):
        self._coll = coll
        self.spec = spec
        self._comment = comment
        self._session = session

    @property
    def name(self) -> str:
        return self.spec.name


class ScopedCollection(BaseCollection):
    """
    One tenant collection seen through one scope.

    `scope_filter` is merged into every filter at the top level, next to whatever the caller wrote,
    so a caller's `$or` can only narrow results, never widen them. `insert_fields` is merged into
    every insert; `None` means this scope may not create rows here.
    """

    def __init__(
        self,
        coll: AsyncCollection[Doc],
        spec: CollectionSpec,
        comment: str,
        session: AsyncClientSession | None,
        *,
        scope_filter: Mapping[str, Any],
        insert_fields: Mapping[str, Any] | None,
    ):
        super().__init__(coll, spec, comment, session)
        self._scope_filter = dict(scope_filter)
        self._insert_fields = None if insert_fields is None else dict(insert_fields)
        # Fields the scope supplies: callers may not name them in filters or in inserted documents.
        self._forbidden = frozenset(scope_filter)
        self._protected = frozenset({"_id"}) | TENANT_FIELDS

    # --- reads -----------------------------------------------------------------------------------

    def _query(self, filter_: Mapping[str, Any] | None, contains: Contains | None = None) -> Doc:
        checked = guards.check_filter(
            filter_, forbidden_fields=self._forbidden, secret_fields=self.spec.secret_fields
        )
        query = {**checked, **self._scope_filter}
        if contains is None:
            return query
        clause = guards.contains_clause(
            contains.text,
            contains.fields,
            forbidden_fields=self._forbidden,
            secret_fields=self.spec.secret_fields,
        )
        return {"$and": [query, clause]}

    def _sort(self, sort: Sequence[tuple[str, int]] | None) -> list[tuple[str, int]] | None:
        return guards.check_sort(sort, secret_fields=self.spec.secret_fields)

    async def find_one(
        self,
        filter: Mapping[str, Any] | None = None,
        *,
        projection: Mapping[str, Any] | None = None,
        sort: Sequence[tuple[str, int]] | None = None,
        reveal: Sequence[str] = (),
    ) -> Doc | None:
        query = self._query(filter)
        proj = guards.build_projection(
            projection, secret_fields=self.spec.secret_fields, reveal=reveal
        )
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
        filter: Mapping[str, Any] | None = None,
        *,
        limit: int,
        projection: Mapping[str, Any] | None = None,
        sort: Sequence[tuple[str, int]] | None = None,
        skip: int = 0,
        reveal: Sequence[str] = (),
        contains: Contains | None = None,
    ) -> list[Doc]:
        """A bounded read: `limit` is required, so no caller can pull a whole collection."""
        query = self._query(filter, contains)
        proj = guards.build_projection(
            projection, secret_fields=self.spec.secret_fields, reveal=reveal
        )
        n = guards.check_limit(limit)
        if isinstance(skip, bool) or not isinstance(skip, int) or skip < 0:
            raise TenancyViolation("skip must be a non-negative integer")
        with translate_errors(self.name):
            cursor = self._coll.find(
                query,
                proj,
                sort=self._sort(sort),
                skip=skip,
                limit=n,
                max_time_ms=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
            return await cursor.to_list(length=n)

    async def count(
        self,
        filter: Mapping[str, Any] | None = None,
        *,
        limit: int | None = None,
        contains: Contains | None = None,
    ) -> int:
        query = self._query(filter, contains)
        extra: dict[str, Any] = {}
        if limit is not None:
            extra["limit"] = guards.check_limit(limit)
        with translate_errors(self.name):
            return await self._coll.count_documents(
                query,
                maxTimeMS=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
                **extra,
            )

    async def aggregate(self, pipeline: Sequence[Mapping[str, Any]]) -> list[Doc]:
        """
        The scope becomes the first `$match`, so no stage can see another tenant's rows, and the
        collection's secret fields are projected away straight after it, so no stage can see those.
        """
        stages = guards.check_pipeline(
            pipeline, forbidden_fields=self._forbidden, secret_fields=self.spec.secret_fields
        )
        full: list[Doc] = [{"$match": dict(self._scope_filter)}]
        if self.spec.secret_fields:
            full.append({"$project": {name: 0 for name in sorted(self.spec.secret_fields)}})
        full.extend(stages)
        with translate_errors(self.name):
            cursor = await self._coll.aggregate(
                full, maxTimeMS=MAX_TIME_MS, comment=self._comment, session=self._session
            )
            return await cursor.to_list(length=guards.MAX_LIMIT)

    # --- writes ----------------------------------------------------------------------------------

    def _check_writable(self, op: str) -> None:
        if self.spec.append_only:
            raise TenancyViolation(f"{self.name} is append-only: {op} is not allowed")

    def _prepare_update(
        self, filter_: Mapping[str, Any], update: Mapping[str, Any], upsert: bool
    ) -> tuple[Doc, Doc]:
        self._check_writable("update")
        query = self._query(filter_)
        if upsert:
            if self._insert_fields is None:
                raise TenancyViolation(f"this scope may not create {self.name} rows")
            guards.check_upsert_filter(filter_)
        checked = guards.check_update(
            update,
            protected=self._protected,
            immutable=self.spec.immutable | self.spec.system_only,
            upsert=upsert,
        )
        if upsert and self._insert_fields is not None:
            # Do not rely on MongoDB copying equality fields out of the filter: state them.
            on_insert = {**checked.get("$setOnInsert", {}), **self._insert_fields}
            checked = {**checked, "$setOnInsert": on_insert}
        return query, checked

    async def insert_one(self, document: Mapping[str, Any]) -> None:
        if self._insert_fields is None:
            raise TenancyViolation(f"this scope may not create {self.name} rows")
        # Tenant fields are never the caller's to set. An org-level view supplies only `org_id`, so a
        # document that names `project_id` is refused: only a ProjectScope may file a row under a project.
        doc = guards.check_insert(
            document, scope_fields=TENANT_FIELDS | frozenset(self._insert_fields)
        )
        with translate_errors(self.name):
            await self._coll.insert_one(
                {**doc, **self._insert_fields}, comment=self._comment, session=self._session
            )

    async def update_one(
        self, filter: Mapping[str, Any], update: Mapping[str, Any], *, upsert: bool = False
    ) -> WriteResult:
        query, checked = self._prepare_update(filter, update, upsert)

        async def run() -> Any:
            with translate_errors(self.name):
                return await self._coll.update_one(
                    query, checked, upsert=upsert, comment=self._comment, session=self._session
                )

        res = await retry_upsert_race(run, upsert and self._session is None)
        return WriteResult(res.matched_count, res.modified_count, id_or_none(res.upserted_id))

    async def update_many(
        self, filter: Mapping[str, Any], update: Mapping[str, Any]
    ) -> WriteResult:
        query, checked = self._prepare_update(filter, update, False)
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
        upsert: bool = False,
        after: bool = True,
        projection: Mapping[str, Any] | None = None,
        reveal: Sequence[str] = (),
    ) -> Doc | None:
        """Atomic read-modify-write: how workers claim a job and how quotas are consumed."""
        query, checked = self._prepare_update(filter, update, upsert)
        proj = guards.build_projection(
            projection, secret_fields=self.spec.secret_fields, reveal=reveal
        )
        ordering = self._sort(sort)

        async def run() -> Doc | None:
            with translate_errors(self.name):
                return await self._coll.find_one_and_update(
                    query,
                    checked,
                    projection=proj,
                    sort=ordering,
                    upsert=upsert,
                    return_document=ReturnDocument.AFTER if after else ReturnDocument.BEFORE,
                    maxTimeMS=MAX_TIME_MS,
                    comment=self._comment,
                    session=self._session,
                )

        return await retry_upsert_race(run, upsert and self._session is None)

    async def delete_one(self, filter: Mapping[str, Any]) -> int:
        self._check_writable("delete")
        query = self._query(filter)
        with translate_errors(self.name):
            res = await self._coll.delete_one(query, comment=self._comment, session=self._session)
        return res.deleted_count

    async def delete_many(self, filter: Mapping[str, Any]) -> int:
        self._check_writable("delete")
        query = self._query(filter)
        with translate_errors(self.name):
            res = await self._coll.delete_many(query, comment=self._comment, session=self._session)
        return res.deleted_count


async def retry_upsert_race[T](run: Callable[[], Awaitable[T]], upsert: bool) -> T:
    """
    Two concurrent upserts on one _id can both miss and both insert; the loser gets a duplicate-key
    error. Running it once more makes it an ordinary update. Anything else, or a second failure,
    is raised as is. Callers pass `upsert=False` inside a transaction: there the server aborts the
    transaction on a duplicate key and reports a race as a write conflict, which Mongo.transaction()
    handles by re-running the whole callback.
    """
    try:
        return await run()
    except DuplicateKey:
        if not upsert:
            raise
        return await run()


def id_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


class IdentityCollection(BaseCollection):
    """
    Users and login tokens belong to no tenant, so there is no scope to inject. The guard here is
    different: only keyed lookups are possible (an `_id` or the other declared lookup key, with a
    string value). Nothing can list or scan identities.
    """

    def _keyed(self, filter_: Mapping[str, Any]) -> Doc:
        checked = guards.check_filter(filter_, secret_fields=self.spec.secret_fields)
        guards.check_keyed(checked, self.spec.lookup_keys)
        return checked

    async def find_one(
        self,
        filter: Mapping[str, Any],
        *,
        projection: Mapping[str, Any] | None = None,
        reveal: Sequence[str] = (),
    ) -> Doc | None:
        query = self._keyed(filter)
        proj = guards.build_projection(
            projection, secret_fields=self.spec.secret_fields, reveal=reveal
        )
        with translate_errors(self.name):
            return await self._coll.find_one(
                query, proj, max_time_ms=MAX_TIME_MS, comment=self._comment, session=self._session
            )

    async def find(
        self,
        filter: Mapping[str, Any],
        *,
        limit: int,
        sort: Sequence[tuple[str, int]] | None = None,
    ) -> list[Doc]:
        query = self._keyed(filter)
        n = guards.check_limit(limit)
        proj = guards.build_projection(None, secret_fields=self.spec.secret_fields)
        with translate_errors(self.name):
            cursor = self._coll.find(
                query,
                proj,
                sort=guards.check_sort(sort, secret_fields=self.spec.secret_fields),
                limit=n,
                max_time_ms=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
            return await cursor.to_list(length=n)

    async def insert_one(self, document: Mapping[str, Any]) -> None:
        doc = guards.check_insert(document, scope_fields=TENANT_FIELDS)
        with translate_errors(self.name):
            await self._coll.insert_one(doc, comment=self._comment, session=self._session)

    async def update_one(self, filter: Mapping[str, Any], update: Mapping[str, Any]) -> WriteResult:
        query = self._keyed(filter)
        checked = guards.check_update(
            update,
            protected=frozenset({"_id"}) | TENANT_FIELDS,
            immutable=self.spec.immutable | self.spec.system_only,
            upsert=False,
        )
        with translate_errors(self.name):
            res = await self._coll.update_one(
                query, checked, comment=self._comment, session=self._session
            )
        return WriteResult(res.matched_count, res.modified_count)

    async def delete_one(self, filter: Mapping[str, Any]) -> int:
        query = self._keyed(filter)
        with translate_errors(self.name):
            res = await self._coll.delete_one(query, comment=self._comment, session=self._session)
        return res.deleted_count

    async def delete_many(self, filter: Mapping[str, Any]) -> int:
        query = self._keyed(filter)
        with translate_errors(self.name):
            res = await self._coll.delete_many(query, comment=self._comment, session=self._session)
        return res.deleted_count


type OrgCollection = Literal[
    "orgs",
    "memberships",
    "projects",
    "invites",
    "audit_events",
    "project_keys",
    "sessions",
    "usage_counters",
    "destinations",
    "connections",
    "deliveries",
    "oauth_states",
    "api_tokens",
    "idempotency_keys",
    "email_jobs",
    "jobs",
    "saved_views",
    "share_links",
    "comments",
    "notification_prefs",
]
type ProjectCollection = Literal[
    "project_keys",
    "sessions",
    "usage_counters",
    "audit_events",
    "destinations",
    "deliveries",
    "oauth_states",
    "jobs",
    "share_links",
    "comments",
]
type IdentityName = Literal["users", "auth_tokens", "device_codes"]

_ORG_ORDER: Final = (
    # Children first, so a purge interrupted half way never leaves rows pointing at a missing parent.
    "usage_counters",
    "idempotency_keys",
    "email_jobs",
    "jobs",
    "deliveries",
    "oauth_states",
    "destinations",
    "connections",
    "share_links",
    "comments",
    "sessions",
    "project_keys",
    "api_tokens",
    "invites",
    "saved_views",
    "notification_prefs",
    "memberships",
    "audit_events",
    "projects",
)

# What one project owns, children first (a delivery names its destination and its session). Its audit events are
# left out on purpose: the org's audit log is the record that the project existed, was deleted, and by whom.
_PROJECT_ORDER: Final = (
    "usage_counters",
    "jobs",
    "deliveries",
    "oauth_states",
    "destinations",
    "share_links",
    "comments",
    "sessions",
    "project_keys",
)


def _spec(name: str) -> CollectionSpec:
    try:
        return SPECS[name]
    except KeyError:
        raise TenancyViolation(f"unknown collection {name!r}") from None


class OrgDb:
    """Everything one organisation owns. Built by Mongo.org(scope); `scope.org_id` is the tenant."""

    def __init__(self, db: Database, scope: OrgScopeLike, session: AsyncClientSession | None):
        self._db = db
        self._org_id = check_id(scope.org_id, "org_id")
        self._session = session
        self._comment = f"{COMMENT_TENANT}{self._org_id}"

    @property
    def org_id(self) -> str:
        return self._org_id

    def coll(self, name: OrgCollection) -> ScopedCollection:
        spec = _spec(name)
        if spec.kind is Kind.SELF:
            scope_filter: dict[str, Any] = {"_id": self._org_id}
            insert_fields: dict[str, Any] | None = None  # orgs are created by system_access only
        elif spec.kind is Kind.ORG:
            scope_filter = {"org_id": self._org_id}
            insert_fields = {"org_id": self._org_id}
        elif spec.kind is Kind.PROJECT:
            scope_filter = {"org_id": self._org_id}
            insert_fields = None  # a project's rows are created through its ProjectScope
        else:
            raise TenancyViolation(f"{name} is not reachable through an org scope")
        return ScopedCollection(
            self._db[name],
            spec,
            self._comment,
            self._session,
            scope_filter=scope_filter,
            insert_fields=insert_fields,
        )

    async def count_all(self) -> dict[str, int]:
        """Rows this org still owns, per collection. After a purge every value must be zero."""
        counts: dict[str, int] = {}
        with translate_errors("org"):
            for name in _ORG_ORDER:
                counts[name] = await self._db[name].count_documents(
                    {"org_id": self._org_id},
                    maxTimeMS=MAX_TIME_MS,
                    comment=self._comment,
                    session=self._session,
                )
            counts["orgs"] = await self._db["orgs"].count_documents(
                {"_id": self._org_id},
                maxTimeMS=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
        return counts

    async def mark_deleting(self, *, now: datetime | None = None) -> bool:
        """
        Start deleting this org: `active` -> `deleting`, once. It is the only change to the org's
        `status` that a tenant's own scope can make (`orgs.status` is system-only otherwise), and it
        is one-way: an org the operator suspended cannot be switched to `deleting` here, and nothing
        in a tenant's reach switches it back. Ingest stops at once (see docs/tenancy.md).

        Atomic, so two admins pressing the button cannot both start a deletion. Returns whether this
        call made the change.
        """
        stamp = now or datetime.now(UTC)
        with translate_errors("org"):
            res = await self._db["orgs"].update_one(
                {"_id": self._org_id, "status": "active"},
                {"$set": {"status": "deleting", "deleting_at": stamp, "updated_at": stamp}},
                comment=self._comment,
                session=self._session,
            )
        return res.modified_count == 1

    async def purge_all(self) -> dict[str, int]:
        """
        Delete every row the org owns, children before parents, the org row last. Refuses unless
        the org is already marked `deleting` (that mark also blocks ingest, see docs/tenancy.md), and is
        safe to re-run after a crash. This is the one place that may bypass append-only collections.
        """
        with translate_errors("org"):
            org = await self._db["orgs"].find_one(
                {"_id": self._org_id},
                {"status": 1},
                max_time_ms=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
            if org is not None and org.get("status") != "deleting":
                raise TenancyViolation("an org must be marked deleting before it can be purged")
            deleted: dict[str, int] = {}
            for name in _ORG_ORDER:
                res = await self._db[name].delete_many(
                    {"org_id": self._org_id}, comment=self._comment, session=self._session
                )
                deleted[name] = res.deleted_count
            res = await self._db["orgs"].delete_one(
                {"_id": self._org_id, "status": "deleting"},
                comment=self._comment,
                session=self._session,
            )
            deleted["orgs"] = res.deleted_count
        return deleted


class ProjectDb:
    """One project's rows. Built by Mongo.project(scope); both ids come from the scope."""

    def __init__(self, db: Database, scope: ProjectScopeLike, session: AsyncClientSession | None):
        self._db = db
        self._org_id = check_id(scope.org_id, "org_id")
        self._project_id = check_id(scope.project_id, "project_id")
        self._session = session
        self._comment = f"{COMMENT_TENANT}{self._org_id}/{self._project_id}"

    @property
    def org_id(self) -> str:
        return self._org_id

    @property
    def project_id(self) -> str:
        return self._project_id

    def coll(self, name: ProjectCollection) -> ScopedCollection:
        spec = _spec(name)
        if spec.kind is not Kind.PROJECT and not (spec.kind is Kind.ORG and spec.project_aware):
            raise TenancyViolation(f"{name} is not reachable through a project scope")
        fields = {"org_id": self._org_id, "project_id": self._project_id}
        return ScopedCollection(
            self._db[name],
            spec,
            self._comment,
            self._session,
            scope_filter=fields,
            insert_fields=fields,
        )

    def _own(self) -> dict[str, str]:
        return {"org_id": self._org_id, "project_id": self._project_id}

    async def count_all(self) -> dict[str, int]:
        """Rows this project still owns, per collection, its own row included. After a purge every value is zero."""
        counts: dict[str, int] = {}
        with translate_errors("project"):
            for name in _PROJECT_ORDER:
                counts[name] = await self._db[name].count_documents(
                    self._own(), maxTimeMS=MAX_TIME_MS, comment=self._comment, session=self._session
                )
            counts["projects"] = await self._db["projects"].count_documents(
                {"_id": self._project_id, "org_id": self._org_id},
                maxTimeMS=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
        return counts

    async def mark_deleting(self, *, now: datetime | None = None) -> bool:
        """
        Start deleting this project: `active` or `suspended` -> `deleting`, once. Atomic, so two owners pressing the
        button cannot both start it; returns whether this call made the change. A tenant's own edits can never reach
        `deleting` (tenancy/projects.py only writes `active` and `suspended`), and it hides the project at once and
        stops its widget (tenancy/sdk_keys.py). The status it had is kept in `status_before`, so an operator can bring
        the project back as it was.
        """
        stamp = now or datetime.now(UTC)
        with translate_errors("project"):
            res = await self._db["projects"].update_one(
                {
                    "_id": self._project_id,
                    "org_id": self._org_id,
                    "status": {"$in": ["active", "suspended"]},
                },
                # A pipeline, so `$status` is read in the same atomic step that replaces it.
                [
                    {
                        "$set": {
                            "status_before": "$status",
                            "status": "deleting",
                            "deleting_at": stamp,
                            "updated_at": stamp,
                        }
                    }
                ],
                comment=self._comment,
                session=self._session,
            )
        return res.modified_count == 1

    async def purge_all(self) -> dict[str, int]:
        """
        Delete every row the project owns, children before parents, the project row last. Its audit events stay.
        Refuses unless the project is already marked `deleting`, and is safe to run again after a crash: a project
        row that is gone is where it ends. The final delete names `deleting` too, so a project an operator brought
        back while this ran is never removed.
        """
        with translate_errors("project"):
            row = await self._db["projects"].find_one(
                {"_id": self._project_id, "org_id": self._org_id},
                {"status": 1},
                max_time_ms=MAX_TIME_MS,
                comment=self._comment,
                session=self._session,
            )
            if row is not None and row.get("status") != "deleting":
                raise TenancyViolation("a project must be marked deleting before it can be purged")
            deleted: dict[str, int] = {}
            for name in _PROJECT_ORDER:
                res = await self._db[name].delete_many(
                    self._own(), comment=self._comment, session=self._session
                )
                deleted[name] = res.deleted_count
            gone = await self._db["projects"].delete_one(
                {"_id": self._project_id, "org_id": self._org_id, "status": "deleting"},
                comment=self._comment,
                session=self._session,
            )
            deleted["projects"] = gone.deleted_count
        return deleted


class IdentityDb:
    """Users and login tokens: no tenant, keyed lookups only."""

    def __init__(self, db: Database, session: AsyncClientSession | None):
        self._db = db
        self._session = session

    def coll(self, name: IdentityName) -> IdentityCollection:
        spec = _spec(name)
        if spec.kind is not Kind.IDENTITY:
            raise TenancyViolation(f"{name} is not an identity collection")
        return IdentityCollection(self._db[name], spec, COMMENT_IDENTITY, self._session)
