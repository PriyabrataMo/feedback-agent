"""
The landing page's sign-up list. It lives in a database of its own (WAITLIST_DB: "showbug" in production),
never next to tenant data, and the collection and field names are the ones the landing page wrote before the
API took the form over, so the documents already there stay valid.

This module only ADDS documents. It never updates, replaces, renames or deletes one, and a sign-up whose
address is already listed changes nothing. The one thing it may create is the unique index on `email`, and
only after checking that no address is listed twice (`ensure_indexes`). Nothing here puts an address in an
error or a report: drivers quote the document in some errors, so they are re-raised as their class only.
"""

from collections.abc import Mapping
from typing import Any, Final

from pymongo.errors import PyMongoError

from .errors import DuplicateKey, Unavailable
from .scoped import Database, translate_errors

COLLECTION: Final = "waitlist"
# What MongoDB names {email: 1}: the landing page created its index under this name.
EMAIL_INDEX: Final = "email_1"
# On every command, so an operator can find them in the server log and profiler.
COMMENT: Final = "waitlist"
SCAN_MS: Final = 30_000


def _why(exc: PyMongoError) -> str:
    code = getattr(exc, "code", None)
    return type(exc).__name__ + (f", code {code}" if code is not None else "")


class Waitlist:
    """The sign-up list. Build it with `Mongo.waitlist(db_name)`."""

    def __init__(self, db: Database):
        self._coll = db[COLLECTION]

    async def add(self, document: Mapping[str, Any]) -> bool:
        """
        List an address unless it is listed already. True when this call added it. A document that exists
        is never touched: `$setOnInsert` writes only when the upsert inserts, and the filter is the address,
        so this dedupes with or without the unique index (which only closes the race between two first
        sign-ups).
        """
        try:
            with translate_errors(COLLECTION):
                result = await self._coll.update_one(
                    {"email": document["email"]},
                    {"$setOnInsert": dict(document)},
                    upsert=True,
                    comment=COMMENT,
                )
        except DuplicateKey:
            return False  # two first sign-ups raced on the unique index: the other one landed
        except PyMongoError as exc:
            raise Unavailable(f"waitlist write failed ({_why(exc)})") from None
        return result.upserted_id is not None

    async def ensure_indexes(self) -> str:
        """
        Make `email` unique if, and only if, that is safe; say what happened. Nothing existing is changed: an
        index on `email` that is there is left as it is, and when an address is listed more than once the
        index is not created, because the build would fail on it and nothing may be merged or removed to
        make room. The answer counts addresses; it never names one. Safe to run again and from several
        machines at once.
        """
        try:
            with translate_errors(COLLECTION):
                for spec in (await self._coll.index_information(comment=COMMENT)).values():
                    if [tuple(pair) for pair in spec["key"]] == [("email", 1)]:
                        if spec.get("unique"):
                            return "email index: already there"
                        return "email index: there, but not unique; left as it is"
                repeated = await self._repeated_addresses()
                if repeated:
                    return (
                        f"email index: NOT created, {repeated} address(es) are listed more than "
                        "once; nothing was changed"
                    )
                await self._coll.create_index(
                    [("email", 1)], unique=True, name=EMAIL_INDEX, comment=COMMENT
                )
        except DuplicateKey:
            return "email index: NOT created, an address was listed twice while it was built"
        except PyMongoError as exc:
            raise Unavailable(f"waitlist index check failed ({_why(exc)})") from None
        return "email index: created"

    async def _repeated_addresses(self) -> int:
        """How many addresses are listed more than once (read only)."""
        cursor = await self._coll.aggregate(
            [
                {"$group": {"_id": "$email", "n": {"$sum": 1}}},
                {"$match": {"n": {"$gt": 1}}},
                {"$count": "n"},
            ],
            allowDiskUse=True,
            maxTimeMS=SCAN_MS,
            comment=COMMENT,
        )
        rows = await cursor.to_list(length=1)
        return int(rows[0]["n"]) if rows else 0
