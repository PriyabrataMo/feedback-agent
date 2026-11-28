"""
Schema migrations for MongoDB, safe for several app instances starting at once.

Each migration has a record in `schema_migrations` (`_id` is its version). To apply one, an instance
first claims it by inserting the record as `applying` with a lease; the unique `_id` means exactly one
instance wins. Losers wait for `applied`. If the winner dies, its lease expires and another instance
takes over with a compare-and-set; steps are idempotent, so repeating them is harmless. Once applied,
the record keeps the checksum of the steps, and a later start that finds different steps raises
MigrationError instead of running code against a schema nobody reviewed.
"""

import asyncio
import hashlib
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from pymongo.errors import DuplicateKeyError

from .ddl import Step, apply_step, describe
from .errors import MigrationError
from .scoped import COMMENT_INTERNAL, Database, translate_errors

log = logging.getLogger("app.db.migrate")

COLLECTION: Final = "schema_migrations"
LEASE_SECONDS: Final = 120


@dataclass(frozen=True, slots=True)
class Migration:
    version: str  # zero-padded and strictly increasing: "0001", "0002", ...
    name: str
    steps: tuple[Step, ...]

    @property
    def checksum(self) -> str:
        return hashlib.sha256(describe(self.steps).encode()).hexdigest()


def validate(migrations: Sequence[Migration]) -> None:
    versions = [m.version for m in migrations]
    if versions != sorted(set(versions)):
        raise MigrationError("migration versions must be unique and in increasing order")
    for m in migrations:
        if not (len(m.version) == 4 and m.version.isdigit()):
            raise MigrationError(f"migration version {m.version!r} must be four digits")


def _now() -> datetime:
    return datetime.now(UTC)


async def apply_pending(
    db: Database,
    migrations: Sequence[Migration],
    *,
    lease_seconds: int = LEASE_SECONDS,
    poll_seconds: float = 0.2,
    now: Callable[[], datetime] = _now,
) -> list[str]:
    """Apply every migration not yet applied, in order. Returns the versions this call applied."""
    validate(migrations)
    coll = db[COLLECTION]
    applied_here: list[str] = []
    with translate_errors(COLLECTION):
        for migration in migrations:
            if await _ensure_applied(
                coll, db, migration, lease_seconds=lease_seconds, poll_seconds=poll_seconds, now=now
            ):
                applied_here.append(migration.version)
        known = {m.version for m in migrations}
        async for rec in coll.find({"status": "applied"}, {"_id": 1}, comment=COMMENT_INTERNAL):
            if rec["_id"] not in known:
                log.warning("database has migration %s that this build does not know", rec["_id"])
    return applied_here


async def _ensure_applied(
    coll: Any,
    db: Database,
    migration: Migration,
    *,
    lease_seconds: int,
    poll_seconds: float,
    now: Callable[[], datetime],
) -> bool:
    """True if this call applied the migration, False if it was already applied (by anyone)."""
    deadline = now() + timedelta(seconds=lease_seconds * 2)
    while True:
        record = await coll.find_one({"_id": migration.version}, comment=COMMENT_INTERNAL)
        if record is None:
            claimed = await _claim_new(coll, migration, lease_seconds, now)
        elif record["status"] == "applied":
            if record["checksum"] != migration.checksum:
                raise _edited_after_applied(migration)
            return False
        else:
            claimed = await _take_over_expired(coll, migration, lease_seconds, now)
        if claimed:
            await _run(coll, db, migration, lease_seconds, now)
            return True
        if now() > deadline:
            raise MigrationError(
                f"timed out waiting for another instance to apply migration {migration.version}"
            )
        await asyncio.sleep(poll_seconds)


def _edited_after_applied(migration: Migration) -> MigrationError:
    return MigrationError(
        f"migration {migration.version} ({migration.name}) was edited after it was applied; "
        "add a new migration instead"
    )


async def _claim_new(
    coll: Any, migration: Migration, lease_seconds: int, now: Callable[[], datetime]
) -> bool:
    started = now()
    try:
        await coll.insert_one(
            {
                "_id": migration.version,
                "name": migration.name,
                "checksum": migration.checksum,
                "status": "applying",
                "started_at": started,
                "lease_expires_at": started + timedelta(seconds=lease_seconds),
            },
            comment=COMMENT_INTERNAL,
        )
    except DuplicateKeyError:
        return False
    return True


async def _take_over_expired(
    coll: Any, migration: Migration, lease_seconds: int, now: Callable[[], datetime]
) -> bool:
    current = now()
    taken = await coll.find_one_and_update(
        {
            "_id": migration.version,
            "status": "applying",
            "lease_expires_at": {"$lt": current},
        },
        {
            "$set": {
                "checksum": migration.checksum,
                "lease_expires_at": current + timedelta(seconds=lease_seconds),
            }
        },
        comment=COMMENT_INTERNAL,
    )
    return taken is not None


async def _run(
    coll: Any, db: Database, migration: Migration, lease_seconds: int, now: Callable[[], datetime]
) -> None:
    log.info("applying migration %s (%s)", migration.version, migration.name)
    for step in migration.steps:
        await apply_step(db, step)
        # Index builds on a large collection can be slow: keep the lease alive between steps.
        await coll.update_one(
            {"_id": migration.version},
            {"$set": {"lease_expires_at": now() + timedelta(seconds=lease_seconds)}},
            comment=COMMENT_INTERNAL,
        )
    await coll.update_one(
        {"_id": migration.version},
        {"$set": {"status": "applied", "applied_at": now()}, "$unset": {"lease_expires_at": ""}},
        comment=COMMENT_INTERNAL,
    )


async def status(db: Database, migrations: Sequence[Migration]) -> list[tuple[str, str]]:
    """(version, 'applied' | 'applying' | 'pending') for each known migration, for the CLI."""
    out: list[tuple[str, str]] = []
    with translate_errors(COLLECTION):
        for migration in migrations:
            rec = await db[COLLECTION].find_one(
                {"_id": migration.version}, comment=COMMENT_INTERNAL
            )
            out.append((migration.version, "pending" if rec is None else str(rec["status"])))
    return out


async def is_current(db: Database, migrations: Sequence[Migration]) -> bool:
    """
    True when every known migration is applied. Writes nothing, which is what production start-up needs
    because production never migrates by itself. A migration edited after it ran raises MigrationError,
    as `apply_pending` would: a build must not run against a schema it did not expect.
    """
    validate(migrations)
    with translate_errors(COLLECTION):
        for migration in migrations:
            rec = await db[COLLECTION].find_one(
                {"_id": migration.version}, comment=COMMENT_INTERNAL
            )
            if rec is None or rec["status"] != "applied":
                return False
            if rec["checksum"] != migration.checksum:
                raise _edited_after_applied(migration)
    return True
