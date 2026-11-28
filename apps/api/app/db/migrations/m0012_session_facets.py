"""
0012: the indexes behind the sessions list's environment filters and the Issues view.

A session carries `env` (browser, OS, device, release, environment, host, page, viewport, language) from the day it
starts, and `issue_id` once it ends (app/insights). The list is filtered by one of them and walked newest first, so each
index here puts the organisation and that field first and ends on the list's own order (`started_at`, then `_id`),
which lets MongoDB read the rows in order and stop at the page size. They are partial: most sessions have no release or
no identified user, and those rows would only make the index larger.

Low-cardinality facets (browser, OS, device, host, page) have no index of their own: the organisation's own list
(`org_started_id`) already walks them in order, and a filter on one of them keeps about as many rows as it drops.

Expand only, so the build that is still running keeps working: it only adds indexes, which that build never names.
"""

from ..ddl import CreateIndex
from ..migrate import Migration

_ORDER = (("started_at", -1), ("_id", -1))


def _by(name: str, field: str) -> CreateIndex:
    return CreateIndex(
        "sessions", name, (("org_id", 1), (field, 1), *_ORDER), partial={field: {"$exists": True}}
    )


STEPS = (
    CreateIndex(
        "sessions",
        "issue_started_id",
        (("org_id", 1), ("issue_id", 1), *_ORDER),
        partial={"issue_id": {"$type": "string"}},
    ),
    _by("release_started_id", "env.release"),
    _by("environment_started_id", "env.environment"),
    _by("user_started_id", "end_user.userId"),
    _by("account_started_id", "end_user.accountId"),
)

MIGRATION = Migration("0012", "session_facets", STEPS)
