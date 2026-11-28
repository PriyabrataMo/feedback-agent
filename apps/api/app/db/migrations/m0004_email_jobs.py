"""
0004: the email outbox. `email_jobs` holds one row per email to send (today: an invitation), written in the same
transaction as the invite it is about. The mail worker claims rows the way it claims deliveries, so the claim
and lease indexes are the same. Finished rows go after 30 days; they hold no link, as it is dropped on settling.
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import COUNT, DATE, ID, OBJECT, maybe, one_of, text, validator
from .m0002_integrations import DELIVERY_STATUSES

_SEALED = text(max_len=8192, pattern=r"^v[0-9]+:")

STEPS = (
    CreateCollection(
        "email_jobs",
        validator(
            [
                "org_id",
                "kind",
                "key",
                "invite_id",
                "to",
                "status",
                "attempts",
                "max_attempts",
                "next_attempt_at",
                "created_at",
            ],
            {
                "org_id": ID,
                "kind": one_of("invite"),
                "key": text(max_len=200),
                "invite_id": ID,
                "to": text(max_len=254),
                # Fernet token (app/tenancy/secretbox.py); present until the job is settled.
                "token_enc": _SEALED,
                "data": OBJECT,
                "status": one_of(*DELIVERY_STATUSES),
                "attempts": COUNT,
                "max_attempts": COUNT,
                "next_attempt_at": DATE,
                "lease_until": maybe(DATE),
                "lease_owner": maybe(text(max_len=100)),
                "last_error": maybe(text(max_len=400, min_len=0)),
                "message_id": text(max_len=200),
                "created_at": DATE,
                "updated_at": DATE,
                "done_at": maybe(DATE),
            },
        ),
    ),
    CreateIndex("email_jobs", "key_unique", (("key", 1),), unique=True),
    CreateIndex("email_jobs", "claim", (("status", 1), ("next_attempt_at", 1))),
    CreateIndex("email_jobs", "lease", (("status", 1), ("lease_until", 1))),
    # The send limits read an org's recent jobs, newest first.
    CreateIndex("email_jobs", "org_created", (("org_id", 1), ("created_at", -1))),
    CreateIndex(
        "email_jobs",
        "done_ttl",
        (("done_at", 1),),
        partial={"status": {"$in": ["succeeded", "dead", "cancelled"]}},
        expire_after_seconds=30 * 24 * 3600,
    ),
)

MIGRATION = Migration("0004", "email_jobs", STEPS)
