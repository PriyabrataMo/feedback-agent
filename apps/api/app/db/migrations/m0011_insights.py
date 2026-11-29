"""
0011: insights. Environment facets, comments and notifications (app/insights, app/notifications).

  * `sessions` carries `env` (browser, OS, device, release, environment, host, page, viewport, language) from the day
    it starts, and `sig` (the failing request and console error) once it ends. The lists filter by one of them and
    walk newest first, so each index puts the organisation and that field first and ends on the list's own order.
    They are partial: most sessions have no release or identified user, and those rows would only make the index
    larger. Browser, OS, device, host and page have few values each and no index of their own: `org_started_id`
    already walks them in order.
  * `comments`: a comment on one session, optionally pinned to a moment of its recording (`at_ms`) and mentioning
    members (`mentions`). The session page reads a session's comments oldest first.
  * `notification_prefs`: one row per member and organisation, the emails that member wants. Absent a row, the
    defaults apply.
  * `email_jobs` carries more than invitations: `kind` gains `report`, `delivery_failed` and `mention`, and only an
    invitation has an `invite_id`.
  * `destinations` and `deliveries` accept the kind `slack`, an incoming webhook.

Expand only, so the build that is still running keeps working: new indexes and collections it never names, and
validators that accept everything they accepted before. Each loosened validator restates the one its collection last
had, with only that change, so what the earlier migrations require still holds.
"""

import copy
from collections.abc import Callable
from typing import Any

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from . import m0002_integrations as m2
from . import m0004_email_jobs as m4
from . import m0007_connections as m7
from .m0001_init import BOOL, COUNT, DATE, ID, maybe, one_of, text, validator

EMAIL_KINDS = ("invite", "report", "delivery_failed", "mention")
DESTINATION_KINDS = (*m2.KINDS, "slack")
_ORDER = (("started_at", -1), ("_id", -1))


def _by(name: str, field: str) -> CreateIndex:
    return CreateIndex(
        "sessions", name, (("org_id", 1), (field, 1), *_ORDER), partial={field: {"$exists": True}}
    )


def _loosen(old: CreateCollection, edit: Callable[[dict[str, Any]], None]) -> CreateCollection:
    schema = copy.deepcopy(dict(old.validator))
    edit(schema["$jsonSchema"])
    return CreateCollection(old.name, schema)


def _email_jobs(schema: dict[str, Any]) -> None:
    schema["required"].remove("invite_id")
    schema["properties"]["kind"] = one_of(*EMAIL_KINDS)


def _kind(schema: dict[str, Any]) -> None:
    schema["properties"]["kind"] = one_of(*DESTINATION_KINDS)


def _step(steps: tuple[Any, ...], name: str) -> CreateCollection:
    return next(s for s in steps if isinstance(s, CreateCollection) and s.name == name)


STEPS = (
    _by("release_started_id", "env.release"),
    _by("environment_started_id", "env.environment"),
    _by("user_started_id", "end_user.userId"),
    _by("account_started_id", "end_user.accountId"),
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
    CreateCollection(
        "notification_prefs",
        validator(
            ["org_id", "user_id", "updated_at"],
            {
                "org_id": ID,
                "user_id": ID,
                "new_report": BOOL,
                "high_severity": BOOL,
                "failing_deliveries": BOOL,
                "mentions": BOOL,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex(
        "notification_prefs", "org_user_unique", (("org_id", 1), ("user_id", 1)), unique=True
    ),
    _loosen(_step(m4.STEPS, "email_jobs"), _email_jobs),
    _loosen(m7._destinations(), _kind),
    _loosen(_step(m2.STEPS, "deliveries"), _kind),
)

MIGRATION = Migration("0011", "insights", STEPS)
