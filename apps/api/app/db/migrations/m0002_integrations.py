"""
0002: integrations. Per-project destinations (Linear, GitHub, webhook), the deliveries outbox that is
also the worker queue, and OAuth states. Sessions of dashboard projects now live in MongoDB, and the
SDK has no session token, so `sessions.session_token_hash` stops being required.
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import (
    BOOL,
    COUNT,
    DATE,
    ID,
    OBJECT,
    TICKET_STATUSES,
    maybe,
    one_of,
    text,
    validator,
)

_SEALED = text(max_len=8192, pattern=r"^v[0-9]+:")
KINDS = ("linear", "github", "webhook")
EVENTS = ("session.completed", "ticket.created")
DELIVERY_STATUSES = ("pending", "running", "succeeded", "dead", "cancelled")

STEPS = (
    CreateCollection(
        "sessions",
        validator(
            ["org_id", "project_id", "prefix", "status", "started_at", "deadline_at"],
            {
                "org_id": ID,
                "project_id": ID,
                "prefix": text(max_len=200),
                "session_token_hash": text(max_len=64, min_len=64, pattern="^[a-f0-9]{64}$"),
                "status": one_of("active", "ended", "abandoned", "cancelled"),
                "started_at": DATE,
                "deadline_at": DATE,
                "ended_at": maybe(DATE),
                "cancelled_at": maybe(DATE),
                "ticket_status": maybe(one_of(*TICKET_STATUSES)),
                "transcript": {"bsonType": "array"},
                "event_segments": COUNT,
                "media_urls": COUNT,
            },
            {
                "$expr": {
                    "$eq": ["$prefix", {"$concat": ["$org_id", "/", "$project_id", "/", "$_id"]}]
                }
            },
        ),
    ),
    CreateCollection(
        "destinations",
        validator(
            ["org_id", "project_id", "kind", "status", "auth", "config", "created_at"],
            {
                "org_id": ID,
                "project_id": ID,
                "kind": one_of(*KINDS),
                "status": one_of("setup", "active", "paused", "error"),
                "auth": one_of("oauth", "api_key", "app", "pat", "secret"),
                "account": OBJECT,
                "config": OBJECT,
                "secret_enc": _SEALED,
                "refresh_enc": maybe(_SEALED),
                "previous_secret_enc": maybe(_SEALED),
                "previous_secret_until": maybe(DATE),
                "token_expires_at": maybe(DATE),
                "health": OBJECT,
                "created_at": DATE,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex("destinations", "org_project", (("org_id", 1), ("project_id", 1), ("status", 1))),
    CreateIndex(
        "destinations",
        "github_installation",
        (("config.installation_id", 1),),
        partial={"kind": "github"},
    ),
    CreateCollection(
        "deliveries",
        validator(
            [
                "org_id",
                "project_id",
                "session_id",
                "destination_id",
                "kind",
                "event",
                "event_id",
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
                "destination_id": ID,
                "kind": one_of(*KINDS),
                "event": one_of(*EVENTS),
                "event_id": ID,
                "key": text(max_len=200),
                "status": one_of(*DELIVERY_STATUSES),
                "attempts": COUNT,
                "max_attempts": COUNT,
                "next_attempt_at": DATE,
                "lease_until": maybe(DATE),
                "lease_owner": maybe(text(max_len=100)),
                "last_error": maybe(text(max_len=400, min_len=0)),
                "last_code": maybe({"bsonType": ["int", "long"]}),
                "last_latency_ms": maybe(COUNT),
                "external_id": maybe(text(max_len=200)),
                "external_url": maybe(text(max_len=2048, pattern="^https://")),
                "test": BOOL,
                "created_at": DATE,
                "updated_at": DATE,
                "done_at": maybe(DATE),
            },
        ),
    ),
    CreateIndex("deliveries", "key_unique", (("key", 1),), unique=True),
    CreateIndex("deliveries", "claim", (("status", 1), ("next_attempt_at", 1))),
    CreateIndex("deliveries", "lease", (("status", 1), ("lease_until", 1))),
    CreateIndex(
        "deliveries", "project_log", (("org_id", 1), ("project_id", 1), ("created_at", -1))
    ),
    CreateIndex(
        "deliveries",
        "destination_due",
        (("destination_id", 1), ("status", 1), ("next_attempt_at", 1)),
    ),
    CreateIndex("deliveries", "session", (("org_id", 1), ("session_id", 1))),
    # Finished rows go after 30 days; dead ones stay until someone retries or removes the destination.
    CreateIndex(
        "deliveries",
        "done_ttl",
        (("done_at", 1),),
        partial={"status": {"$in": ["succeeded", "cancelled"]}},
        expire_after_seconds=30 * 24 * 3600,
    ),
    CreateCollection(
        "oauth_states",
        {
            "$jsonSchema": {
                "bsonType": "object",
                "required": [
                    "_id",
                    "org_id",
                    "project_id",
                    "user_id",
                    "provider",
                    "created_at",
                    "expires_at",
                ],
                "properties": {
                    "_id": text(max_len=64, min_len=64, pattern="^[a-f0-9]{64}$"),
                    "org_id": ID,
                    "project_id": ID,
                    "user_id": ID,
                    "provider": one_of("linear", "github"),
                    "verifier_enc": _SEALED,
                    "used_at": maybe(DATE),
                    "created_at": DATE,
                    "expires_at": DATE,
                },
            }
        },
    ),
    CreateIndex("oauth_states", "expires_ttl", (("expires_at", 1),), expire_after_seconds=0),
)

MIGRATION = Migration("0002", "integrations", STEPS)
