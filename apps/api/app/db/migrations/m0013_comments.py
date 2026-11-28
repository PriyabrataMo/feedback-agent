"""
0013: comments on a session. A comment belongs to one session of one project and is written by one member; it may be
pinned to a moment of the recording (`at_ms`, milliseconds from its start), which is what the player seeks to when the
comment is clicked, and it may @mention teammates (`mentions`, their user ids, checked against the organisation's members
when it is written). The session page reads every comment of a session in the order they were made.

Expand only: a new collection the build that is still running never names.
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import COUNT, DATE, ID, maybe, text, validator

STEPS = (
    CreateCollection(
        "comments",
        validator(
            ["org_id", "project_id", "session_id", "author_id", "body", "created_at"],
            {
                "org_id": ID,
                "project_id": ID,
                "session_id": ID,
                "author_id": ID,
                "body": text(max_len=4000),
                "at_ms": maybe(COUNT),
                "mentions": {"bsonType": "array", "maxItems": 20, "items": ID},
                "created_at": DATE,
                "edited_at": maybe(DATE),
            },
        ),
    ),
    CreateIndex(
        "comments",
        "session_created",
        (("org_id", 1), ("session_id", 1), ("created_at", 1), ("_id", 1)),
    ),
)

MIGRATION = Migration("0013", "comments", STEPS)
