"""
Cursor pagination for the lists that grow. A page is `limit` rows, newest first; `nextCursor` says where the
next page starts, or is null on the last one. Rows are ordered by a date and then by id, so a page boundary
never skips or repeats a row even when many share a timestamp.

A cursor is opaque to clients (base64url of the last row's date and id). It is only ever a position: the
server filters by "older than this", inside the scope the caller already proved, so a forged cursor can
only move a caller around their own rows. A malformed one is a 422 `invalid_cursor`.
"""

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from .tenancy.errors import Invalid
from .tenancy.ids import is_id

_MAX_CURSOR_CHARS: Final = 200


@dataclass(frozen=True, slots=True)
class Page:
    limit: int
    after: tuple[datetime, str] | None = None


def parse(limit: int | None, cursor: str | None, *, default: int) -> Page:
    """A page from the query string. The route has already bounded `limit`; "" means no cursor."""
    return Page(default if limit is None else limit, _decode(cursor) if cursor else None)


def _decode(cursor: object) -> tuple[datetime, str]:
    if not isinstance(cursor, str) or len(cursor) > _MAX_CURSOR_CHARS:
        raise Invalid("invalid_cursor")
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        stamp, row_id = raw
        at = datetime.fromisoformat(stamp)
    except (binascii.Error, ValueError, TypeError, UnicodeDecodeError):
        raise Invalid("invalid_cursor") from None
    if at.tzinfo is None or not is_id(row_id):
        raise Invalid("invalid_cursor")
    return at.astimezone(UTC), row_id


def encode(at: datetime, row_id: str) -> str:
    body = json.dumps([at.astimezone(UTC).isoformat(), row_id], separators=(",", ":"))
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")


def after_filter(field: str, page: Page) -> dict[str, Any]:
    """The filter for rows strictly after the cursor, newest first. Merge it into the caller's own."""
    if page.after is None:
        return {}
    at, row_id = page.after
    return {"$or": [{field: {"$lt": at}}, {field: at, "_id": {"$lt": row_id}}]}


def window(
    rows: list[dict[str, Any]], page: Page, field: str
) -> tuple[list[dict[str, Any]], str | None]:
    """Cut the `limit + 1` rows a query fetched down to the page, and name where the next one starts."""
    if len(rows) <= page.limit:
        return rows, None
    kept = rows[: page.limit]
    last = kept[-1]
    return kept, encode(last[field], last["_id"])
