"""
0010: triage. A session gets a state (`triage`), an assignee (`assignee_id`) and a priority (`priority`), and people
keep named filters over the sessions list (`saved_views`). 0008 and 0009 belong to other changes.

Expand only, so the build that is still running keeps working: the new session fields are optional (a row without
them reads as `new`, unassigned, no priority, so nothing is backfilled and the old build's new rows need no touch-up),
the sessions validator only gains optional properties, and the new collection and indexes are ones that build never
names. The list filters treat a missing field as its default: `triage=new` matches a row with no `triage` at all.
"""

import copy
from typing import Any

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from . import m0002_integrations as m2
from .m0001_init import BOOL, DATE, ID, OBJECT, maybe, one_of, text, validator

# Copies, not imports of app/sessions.py: an applied migration must never change.
TRIAGE = ("new", "triaged", "in_progress", "resolved", "ignored")
PRIORITIES = ("urgent", "high", "medium", "low")

_ORDER = (("started_at", -1), ("_id", -1))


def _sessions() -> CreateCollection:
    """The sessions validator as 0002 last wrote it, plus the three optional triage fields."""
    legacy = next(s for s in m2.STEPS if isinstance(s, CreateCollection) and s.name == "sessions")
    schema: dict[str, Any] = copy.deepcopy(dict(legacy.validator))
    properties = schema["$and"][0]["$jsonSchema"]["properties"]
    properties["triage"] = one_of(*TRIAGE)
    properties["assignee_id"] = maybe(ID)
    properties["priority"] = maybe(one_of(*PRIORITIES))
    return CreateCollection("sessions", schema)


STEPS = (
    _sessions(),
    # Each filter puts its equality first and ends on the list's own order, so a page is read in index order and
    # stops at its size (the reasoning of 0006). A missing field is indexed as null, which is what `new` (`$in:
    # [null, "new"]`) and `none` (`null`) read, so the indexes are whole, not partial: a `$type` partial index is
    # one MongoDB never picks for an equality on that field.
    CreateIndex("sessions", "org_triage_started_id", (("org_id", 1), ("triage", 1), *_ORDER)),
    CreateIndex(
        "sessions",
        "project_triage_started_id",
        (("org_id", 1), ("project_id", 1), ("triage", 1), *_ORDER),
    ),
    CreateIndex(
        "sessions", "org_assignee_started_id", (("org_id", 1), ("assignee_id", 1), *_ORDER)
    ),
    CreateIndex("sessions", "org_priority_started_id", (("org_id", 1), ("priority", 1), *_ORDER)),
    CreateCollection(
        "saved_views",
        validator(
            ["org_id", "owner_id", "name", "shared", "filter", "created_at", "updated_at"],
            {
                "org_id": ID,
                "owner_id": ID,
                "name": text(max_len=60),
                "shared": BOOL,
                # The sessions list's filter, checked by the application (app/tenancy/views.py): it grows with
                # the list, and a validator would have to grow with it.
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
)

MIGRATION = Migration("0010", "triage", STEPS)
