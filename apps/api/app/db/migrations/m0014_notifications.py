"""
0014: notifications. Three things change, none of which the build that is still running reads or writes:

  * `notification_prefs` holds one row per member and organisation: which emails that member wants (a new report, a
    high-severity report, deliveries that keep failing, a mention). Absent a row, the defaults apply.
  * `email_jobs` is the mail outbox and now carries more than invitations: `kind` gains `report`, `delivery_failed`
    and `mention`, and `invite_id` is no longer required (only an invitation has one).
  * `destinations` and `deliveries` accept the kind `slack`: an incoming-webhook URL whose messages go through the same
    queue, retries and log as every other destination.

Each of the last three restates its collection's validator from the migration that last set it, with only that change,
so what those migrations require still holds. A later migration that changes one of these validators must start from
this one.
"""

import copy
from collections.abc import Callable
from typing import Any

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from . import m0002_integrations as m2
from . import m0004_email_jobs as m4
from . import m0007_connections as m7
from .m0001_init import BOOL, DATE, ID, one_of, validator

EMAIL_KINDS = ("invite", "report", "delivery_failed", "mention")
DESTINATION_KINDS = (*m2.KINDS, "slack")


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
    CreateIndex("notification_prefs", "org_user_unique", (("org_id", 1), ("user_id", 1)), unique=True),
    _loosen(_step(m4.STEPS, "email_jobs"), _email_jobs),
    _loosen(m7._destinations(), _kind),
    _loosen(_step(m2.STEPS, "deliveries"), _kind),
)

MIGRATION = Migration("0014", "notifications", STEPS)
