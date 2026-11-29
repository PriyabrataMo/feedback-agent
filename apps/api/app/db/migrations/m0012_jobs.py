"""
0012: the job queue. `jobs` holds the worker's work that is neither a delivery nor an email: finalising a
recording when its session ends (`finalize`), expiring an organisation's old sessions (`expire`) and purging an
organisation that was deleted (`purge_org`). The worker claims rows the way it claims deliveries and email, so the
claim and lease indexes are the same, and finished rows go after 30 days.

Expand only, so the build that is still running keeps working: it adds a collection that build never names.

It was 0008, then 0009, on branches that were never merged; it takes the next free number on main.
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import COUNT, DATE, ID, OBJECT, maybe, one_of, text, validator
from .m0002_integrations import DELIVERY_STATUSES

STEPS = (
    CreateCollection(
        "jobs",
        validator(
            [
                "org_id",
                "kind",
                "key",
                "status",
                "attempts",
                "max_attempts",
                "next_attempt_at",
                "created_at",
            ],
            {
                "org_id": ID,
                "project_id": ID,
                "session_id": ID,
                "kind": one_of("finalize", "expire", "purge_org"),
                # One row per piece of work: `finalize:<session>`, `expire:<org>:<day>`, `purge_org:<org>:<day>`.
                # A second insert of the same work fails on the unique index, which is how any number of
                # workers can ask for it without queueing it twice.
                "key": text(max_len=200),
                "data": OBJECT,
                "status": one_of(*DELIVERY_STATUSES),
                "attempts": COUNT,
                "max_attempts": COUNT,
                "next_attempt_at": DATE,
                "lease_until": maybe(DATE),
                "lease_owner": maybe(text(max_len=100)),
                "last_error": maybe(text(max_len=400, min_len=0)),
                "created_at": DATE,
                "updated_at": DATE,
                "done_at": maybe(DATE),
            },
        ),
    ),
    CreateIndex("jobs", "key_unique", (("key", 1),), unique=True),
    CreateIndex("jobs", "claim", (("status", 1), ("next_attempt_at", 1))),
    CreateIndex("jobs", "lease", (("status", 1), ("lease_until", 1))),
    CreateIndex(
        "jobs",
        "done_ttl",
        (("done_at", 1),),
        partial={"status": {"$in": ["succeeded", "dead", "cancelled"]}},
        expire_after_seconds=30 * 24 * 3600,
    ),
)

MIGRATION = Migration("0012", "jobs", STEPS)
