"""
Records the commands a test sends to MongoDB, read off the wire by PyMongo's monitoring hook.

The data layer tags every command with a `comment` naming its scope (see app/db/scoped.py). That tag
is how an operator finds a tenant's queries in the server log and profiler, so a command that reaches
a collection without one is a defect: this is the check that proves none does.
"""

from dataclasses import dataclass
from typing import Any

from pymongo import monitoring

# Commands that read or write documents. DDL, handshake and transaction control commands carry no tag.
_CRUD = frozenset(
    {"find", "aggregate", "insert", "update", "delete", "findAndModify", "count", "distinct"}
)
_TAG_PREFIXES = ("t=", "sys:", "idn", "int")


@dataclass(frozen=True)
class Seen:
    command: str
    database: str
    collection: str | None
    comment: Any
    in_transaction: bool
    max_time_ms: int | None = None
    limit: int | None = None
    # What a `find` asked for, so a test can ask the server how it would run exactly that.
    filter: Any = None
    sort: Any = None
    projection: Any = None


class CommandSpy(monitoring.CommandListener):
    def __init__(self) -> None:
        self.events: list[Seen] = []

    def reset(self) -> None:
        self.events.clear()

    # --- CommandListener ------------------------------------------------------------------------

    def started(self, event: monitoring.CommandStartedEvent) -> None:
        name = event.command_name
        cmd = event.command
        if name == "getMore":
            collection = cmd.get("collection")
        elif name in _CRUD:
            collection = cmd.get(name)
        else:
            return
        self.events.append(
            Seen(
                command=name,
                database=event.database_name,
                collection=collection if isinstance(collection, str) else None,
                comment=cmd.get("comment"),
                in_transaction=cmd.get("autocommit") is False,
                max_time_ms=cmd.get("maxTimeMS"),
                limit=cmd.get("limit"),
                filter=cmd.get("filter"),
                sort=cmd.get("sort"),
                projection=cmd.get("projection"),
            )
        )

    def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
        pass

    def failed(self, event: monitoring.CommandFailedEvent) -> None:
        pass

    # --- assertions -----------------------------------------------------------------------------

    def on(self, database: str) -> list[Seen]:
        return [e for e in self.events if e.database == database]

    def untagged(self, database: str) -> list[Seen]:
        """CRUD commands against `database` whose comment is missing or not one of our tags."""
        return [
            e
            for e in self.on(database)
            if e.command
            != "getMore"  # the driver copies the tag onto getMore only for some servers
            and not (isinstance(e.comment, str) and e.comment.startswith(_TAG_PREFIXES))
        ]
