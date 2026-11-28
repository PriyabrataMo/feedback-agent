"""
0011: triage. A session gets a state (`triage`), an assignee (`assignee_id`) and a priority (`priority`), people
keep named filters over the sessions list (`saved_views`), and a session can be shared with someone outside the
organisation through an expiring link (`share_links`).

Expand only, so the build that is still running keeps working: the new session fields are optional (a row without
them reads as `new`, unassigned, no priority, so nothing is backfilled and the old build's new rows need no touch-up),
the validator only gains optional properties, and the two collections and the indexes are ones that build never
names. The list filters treat a missing field as its default: `triage=new` matches a row with no `triage` at all.

The numbering: 0009 and 0010 belong to the project purge and the device login (agentfix), so this is 0011.
"""

import copy
from typing import Any

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from . import m0002_integrations as m2
from .m0001_init import BOOL, DATE, ID, OBJECT, maybe, one_of, text, validator

TRIAGE = ("new", "triaged", "in_progress", "resolved", "ignored")
PRIORITIES = ("urgent", "high", "medium", "low")

_SHA256_HEX = "^[a-f0-9]{64}$"
_ORDER = (("started_at", -1), ("_id", -1))
# A link row outlives its expiry by this long, so the owner can still see who shared what; then the database drops it.
KEEP_AFTER_EXPIRY_SECONDS = 30 * 24 * 3600


def _json_schema(check: dict[str, Any]) -> dict[str, Any]:
    """The `$jsonSchema` part of a validator, whether or not it sits inside an `$and` with other checks."""
    return (check["$and"][0] if "$and" in check else check)["$jsonSchema"]


def _sessions() -> CreateCollection:
    """The sessions validator as it stands (0002 wrote it last), plus the three optional triage fields."""
    legacy = next(s for s in m2.STEPS if isinstance(s, CreateCollection) and s.name == "sessions")
    schema = copy.deepcopy(dict(legacy.validator))
    properties = _json_schema(schema)["properties"]
    properties["triage"] = one_of(*TRIAGE)
    properties["assignee_id"] = maybe(ID)
    properties["priority"] = maybe(one_of(*PRIORITIES))
    return CreateCollection("sessions", schema)


STEPS = (
    _sessions(),
    # The triage filters, each equality first and ending on the list's own order, so a page is read in index order
    # and stops at its size (the same reasoning as 0006). A missing `triage` is indexed as null, which `$in: [null,
    # "new"]` reads. The assignee and priority indexes hold only rows that have one: most have neither.
    CreateIndex("sessions", "org_triage_started_id", (("org_id", 1), ("triage", 1), *_ORDER)),
    CreateIndex(
        "sessions",
        "project_triage_started_id",
        (("org_id", 1), ("project_id", 1), ("triage", 1), *_ORDER),
    ),
    CreateIndex(
        "sessions",
        "org_assignee_started_id",
        (("org_id", 1), ("assignee_id", 1), *_ORDER),
        partial={"assignee_id": {"$type": "string"}},
    ),
    CreateIndex(
        "sessions",
        "org_priority_started_id",
        (("org_id", 1), ("priority", 1), *_ORDER),
        partial={"priority": {"$type": "string"}},
    ),
    CreateCollection(
        "saved_views",
        validator(
            ["org_id", "owner_id", "name", "shared", "filter", "created_at", "updated_at"],
            {
                "org_id": ID,
                "owner_id": ID,
                "name": text(max_len=60),
                "shared": BOOL,
                # The sessions list's filter (project, status, triage, assignee, priority, range, q, order),
                # checked by the application: it grows with the list, a validator would have to as well.
                "filter": OBJECT,
                "created_at": DATE,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex("saved_views", "org_owner", (("org_id", 1), ("owner_id", 1), ("created_at", 1))),
    CreateIndex(
        "saved_views", "org_shared", (("org_id", 1), ("created_at", 1)), partial={"shared": True}
    ),
    CreateCollection(
        "share_links",
        validator(
            [
                "org_id",
                "project_id",
                "session_id",
                "token_hash",
                "created_by",
                "created_at",
                "expires_at",
                "purge_at",
            ],
            {
                "org_id": ID,
                "project_id": ID,
                "session_id": ID,
                "token_hash": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                "created_by": ID,
                "created_at": DATE,
                "expires_at": DATE,
                "revoked_at": maybe(DATE),
                "revoked_by": maybe(ID),
                "purge_at": DATE,
            },
        ),
    ),
    # The secret's hash is the lookup key: unique, and the only way a link is found.
    CreateIndex("share_links", "token_hash_unique", (("token_hash", 1),), unique=True),
    CreateIndex(
        "share_links", "org_session_created", (("org_id", 1), ("session_id", 1), ("created_at", -1))
    ),
    CreateIndex("share_links", "purge_ttl", (("purge_at", 1),), expire_after_seconds=0),
)

MIGRATION = Migration("0011", "triage", STEPS)
