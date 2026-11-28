"""
0009: deleting a project. A project's owner can delete it: it is marked `deleting` at once and, after a grace
period, a `purge_project` job removes its objects and rows (app/tenancy/project_deletion.py).

Expand only, so the build that is still running keeps working. The job kind is added to the enum of `jobs.kind`,
which that build never writes; the `projects.status` enum already allows `deleting` (0001). The index lists the
projects that are waiting to be purged without reading every project: it holds only those rows.
"""

import copy

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from . import m0008_jobs as m8
from .m0001_init import one_of

KINDS = ("finalize", "expire", "purge_org", "purge_project")


def _jobs() -> CreateCollection:
    old = next(s for s in m8.STEPS if isinstance(s, CreateCollection) and s.name == "jobs")
    schema = copy.deepcopy(dict(old.validator))
    schema["$jsonSchema"]["properties"]["kind"] = one_of(*KINDS)
    return CreateCollection("jobs", schema)


STEPS = (
    _jobs(),
    CreateIndex("projects", "deleting_due", (("deleting_at", 1),), partial={"status": "deleting"}),
)

MIGRATION = Migration("0009", "project_purge", STEPS)
