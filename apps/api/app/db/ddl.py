"""
Declarative schema steps. A migration is a tuple of these; `apply_step` makes MongoDB match one.

Every step is idempotent (creating what exists is a no-op or a collMod), so a migration that was
interrupted half way is simply run again. The steps are plain data, which is also what a migration's
checksum is computed from: editing an applied migration changes the checksum and is refused.
"""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from pymongo.errors import OperationFailure

from .scoped import Database

_NAMESPACE_EXISTS = 48
_INDEX_NOT_FOUND = 27
_NAMESPACE_NOT_FOUND = 26


@dataclass(frozen=True, slots=True)
class CreateCollection:
    """Create the collection with a $jsonSchema validator, or update the validator if it exists."""

    name: str
    validator: Mapping[str, Any]
    level: Literal["strict", "moderate"] = "strict"
    action: Literal["error", "warn"] = "error"


@dataclass(frozen=True, slots=True)
class CreateIndex:
    collection: str
    name: str
    keys: tuple[tuple[str, int], ...]
    unique: bool = False
    partial: Mapping[str, Any] | None = None
    expire_after_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class DropIndex:
    collection: str
    name: str


@dataclass(frozen=True, slots=True)
class Backfill:
    """
    Data the new schema expects, written by `run` against the raw database. It must be safe to repeat (an
    interrupted migration runs again) and must only add: the build that is still running keeps reading the
    old fields. Only its `name` is part of the checksum.
    """

    name: str
    run: Callable[[Database], Awaitable[None]] = field(compare=False, repr=False)


type Step = CreateCollection | CreateIndex | DropIndex | Backfill


def describe(steps: Sequence[Step]) -> str:
    """Canonical text of a migration's steps, the input to its checksum."""
    return json.dumps(
        [
            {type(s).__name__: {"name": s.name} if isinstance(s, Backfill) else asdict(s)}
            for s in steps
        ],
        sort_keys=True,
        separators=(",", ":"),
    )


async def apply_step(db: Database, step: Step) -> None:
    match step:
        case CreateCollection():
            options: dict[str, Any] = {
                "validator": dict(step.validator),
                "validationLevel": step.level,
                "validationAction": step.action,
            }
            exists = await db.list_collection_names(filter={"name": step.name})
            if not exists:
                try:
                    await db.create_collection(step.name, **options)
                    return
                except OperationFailure as exc:
                    if exc.code != _NAMESPACE_EXISTS:
                        raise
            await db.command({"collMod": step.name, **options})
        case CreateIndex():
            kwargs: dict[str, Any] = {"name": step.name, "unique": step.unique}
            if step.partial is not None:
                kwargs["partialFilterExpression"] = dict(step.partial)
            if step.expire_after_seconds is not None:
                kwargs["expireAfterSeconds"] = step.expire_after_seconds
            await db[step.collection].create_index(list(step.keys), **kwargs)
        case DropIndex():
            try:
                await db[step.collection].drop_index(step.name)
            except OperationFailure as exc:
                if exc.code not in (_INDEX_NOT_FOUND, _NAMESPACE_NOT_FOUND):
                    raise
        case Backfill():
            await step.run(db)
