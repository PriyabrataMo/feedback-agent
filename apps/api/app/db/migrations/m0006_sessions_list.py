"""
0006: the indexes behind the dashboard's sessions list. The list is filtered by project and status, limited to
a time range, and walked in pages newest or oldest first (`started_at`, then `_id`, so a page boundary never
skips a row). Each index puts the equality filters first and ends on that sort, so MongoDB reads the rows in
order and stops at the page size, where `project_started` (no `_id`) made it sort everything that matched.

Safe while the previous build runs: it only adds indexes, which that build never names, and the builds are
online. `project_started` stays because that build still uses it; once none runs, a later migration can drop it,
since `project_started_id` covers it.
"""

from ..ddl import CreateIndex
from ..migrate import Migration

_ORDER = (("started_at", -1), ("_id", -1))

STEPS = (
    CreateIndex("sessions", "org_started_id", (("org_id", 1), *_ORDER)),
    CreateIndex("sessions", "project_started_id", (("org_id", 1), ("project_id", 1), *_ORDER)),
    CreateIndex("sessions", "status_started_id", (("org_id", 1), ("status", 1), *_ORDER)),
    CreateIndex(
        "sessions",
        "project_status_started_id",
        (("org_id", 1), ("project_id", 1), ("status", 1), *_ORDER),
    ),
)

MIGRATION = Migration("0006", "sessions_list", STEPS)
