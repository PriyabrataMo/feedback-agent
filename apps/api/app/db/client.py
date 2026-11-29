"""
The MongoDB connection, and the one place guarded views are made.

    mongo = await Mongo.connect(uri, db_name)      # inside the running event loop
    await mongo.migrate()
    project = await mongo.org(scope).coll("projects").find_one({"_id": project_id})

Everything here is awaited: PyMongo's async client does its network I/O on the event loop. Work that
really blocks (password hashing, file and object-storage I/O) is the caller's to push through
`asyncio.to_thread`; nothing in this package does it for them.

`transaction()` runs a callback in a multi-document transaction. It needs a replica set (Atlas always
is one, and `connect` refuses a standalone server). MongoDB re-runs the callback from the top after a
transient failure, so keep it to database work: no HTTP calls, no storage writes, no in-memory
counters inside it.
"""

from collections.abc import Awaitable, Callable, Sequence
from types import TracebackType
from typing import Any, Final, Self

import pymongo
from pymongo import AsyncMongoClient
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.errors import AutoReconnect, PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from .errors import DbError, Unavailable
from .migrate import apply_pending, is_current
from .migrate import status as migration_states
from .migrations import MIGRATIONS
from .scoped import (
    TRANSIENT,
    Database,
    Doc,
    IdentityDb,
    OrgDb,
    OrgScopeLike,
    ProjectDb,
    ProjectScopeLike,
    translate_errors,
)
from .system_access import SystemDb, purpose_named

APP_NAME: Final = "showbug-api"
_UNKNOWN_COMMIT: Final = "UnknownTransactionCommitResult"


class _Views:
    """Builds guarded views over one database, optionally bound to one transaction."""

    def __init__(self, db: Database, session: AsyncClientSession | None = None):
        self._db = db
        self._session = session

    def org(self, scope: OrgScopeLike) -> OrgDb:
        return OrgDb(self._db, scope, self._session)

    def project(self, scope: ProjectScopeLike) -> ProjectDb:
        return ProjectDb(self._db, scope, self._session)

    def identity(self) -> IdentityDb:
        return IdentityDb(self._db, self._session)

    def system(self, purpose: str) -> SystemDb:
        return SystemDb(self._db, purpose_named(purpose), self._session)


# A transaction's whole budget, its retries included. PyMongo alone retries a transient failure for two
# minutes, so with MongoDB unreachable a request would wait that long; it gets a 503 well within this.
TRANSACTION_TIMEOUT: Final = 30.0


class Tx(_Views):
    """The same guarded views, bound to one transaction. Only `Mongo.transaction` makes these."""


class Mongo(_Views):
    def __init__(self, client: AsyncMongoClient[Doc], db_name: str):
        super().__init__(client[db_name])
        self._client = client
        self.db_name = db_name

    @classmethod
    async def connect(
        cls,
        uri: str,
        db_name: str,
        *,
        app_name: str = APP_NAME,
        server_selection_timeout_ms: int = 5000,
        event_listeners: Sequence[Any] = (),
        **options: Any,
    ) -> Self:
        """
        Build the client inside the running loop (PyMongo binds it lazily on first use) and check the
        server is reachable and is a replica set. The URI can carry credentials: it is never logged
        or put in an error message.
        """
        client: AsyncMongoClient[Doc] = AsyncMongoClient(
            uri,
            tz_aware=True,
            appname=app_name,
            serverSelectionTimeoutMS=server_selection_timeout_ms,
            w="majority",
            event_listeners=list(event_listeners),
            **options,
        )
        try:
            await _require_replica_set(client)
        except BaseException:
            await client.close()
            raise
        return cls(client, db_name)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.close()

    async def ping(self) -> None:
        """Raise Unavailable unless MongoDB answers. For the readiness probe."""
        with translate_errors("server"):
            await self._db.command("ping")

    async def migrate(self) -> list[str]:
        """Bring the schema up to date. Safe to call from every instance at once."""
        return await apply_pending(self._db, MIGRATIONS)

    async def rerun_backfill[T](self, run: Callable[[Database], Awaitable[T]]) -> T:
        """An operator running a migration's backfill again by hand (`python -m app.cli`): they are idempotent."""
        return await run(self._db)

    async def migration_status(self) -> list[tuple[str, str]]:
        """(version, 'applied' | 'applying' | 'pending') for each migration this build knows."""
        return await migration_states(self._db, MIGRATIONS)

    async def schema_is_current(self) -> bool:
        """
        True once every migration this build knows is applied. Changes nothing; raises MigrationError
        if one was edited after it ran. Production start-up asks this instead of migrating.
        """
        return await is_current(self._db, MIGRATIONS)

    async def transaction[T](self, fn: Callable[[Tx], Awaitable[T]]) -> T:
        """
        Run `fn` atomically: every write it makes through the `Tx` commits together or not at all.
        Snapshot reads, majority writes. `fn` may run more than once.
        """

        async def body(session: AsyncClientSession) -> T:
            return await fn(Tx(self._db, session))

        try:
            with pymongo.timeout(TRANSACTION_TIMEOUT):
                async with self._client.start_session() as session:
                    return await session.with_transaction(
                        body,
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern("majority"),
                    )
        except PyMongoError as exc:
            # Failures that survived MongoDB's own retries: report "try again later", not a driver error.
            if (
                exc.timeout
                or isinstance(exc, AutoReconnect)
                or exc.has_error_label(TRANSIENT)
                or exc.has_error_label(_UNKNOWN_COMMIT)
            ):
                raise Unavailable("MongoDB could not complete the transaction") from exc
            raise


async def _require_replica_set(client: AsyncMongoClient[Doc]) -> None:
    with translate_errors("server"):
        hello = await client.admin.command("hello")
    if "setName" in hello or hello.get("msg") == "isdbgrid":
        return
    if hello.get("isreplicaset"):
        raise DbError(
            "MongoDB was started with --replSet but the set is not initiated (rs.initiate())"
        )
    raise DbError(
        "MongoDB must run as a replica set because the API uses transactions. Atlas always does; "
        "docs/deploy.md shows how to run one locally."
    )
