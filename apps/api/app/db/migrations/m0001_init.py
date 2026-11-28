"""
0001: every collection, its $jsonSchema validator, and its indexes.

The validators are a second line of defence behind app/db/scoped.py. A row that lacks its tenant
fields, carries a malformed id, or (for sessions) a storage prefix that does not start with its own
org and project is rejected by MongoDB itself, whatever code tried to write it.

Fields not listed under `properties` are allowed, so adding a field does not need a migration;
changing the type or enum of a listed field, or adding an index, does.
"""

from typing import Any

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from ..specs import ID_PATTERN

type Schema = dict[str, Any]

_SLUG = "^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$"
_SHA256_HEX = "^[a-f0-9]{64}$"
_PUBLIC_KEY = "^pk_[A-Za-z0-9_-]{6,64}$"
_ACTION = r"^[a-z][a-z_]*(\.[a-z][a-z_]*)*$"

ID: Schema = {"bsonType": "string", "pattern": ID_PATTERN}
DATE: Schema = {"bsonType": "date"}
BOOL: Schema = {"bsonType": "bool"}
COUNT: Schema = {"bsonType": ["int", "long"], "minimum": 0}
OBJECT: Schema = {"bsonType": "object"}


def text(*, max_len: int, min_len: int = 1, pattern: str | None = None) -> Schema:
    schema: Schema = {"bsonType": "string", "minLength": min_len, "maxLength": max_len}
    if pattern is not None:
        schema["pattern"] = pattern
    return schema


def one_of(*values: str) -> Schema:
    return {"bsonType": "string", "enum": list(values)}


def maybe(schema: Schema) -> Schema:
    return {"anyOf": [schema, {"bsonType": "null"}]}


def strings(*, max_items: int, max_len: int) -> Schema:
    return {
        "bsonType": "array",
        "maxItems": max_items,
        "items": {"bsonType": "string", "minLength": 1, "maxLength": max_len},
    }


def validator(
    required: list[str], properties: dict[str, Schema], *extra: dict[str, Any]
) -> dict[str, Any]:
    schema = {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["_id", *required],
            "properties": {"_id": ID, **properties},
        }
    }
    return {"$and": [schema, *extra]} if extra else schema


TICKET_STATUSES = ("pending", "creating", "created", "failed", "skipped", "review", "rejected")

STEPS = (
    # --- tenants and people ---------------------------------------------------------------------
    CreateCollection(
        "orgs",
        validator(
            ["name", "slug", "status", "created_at"],
            {
                "name": text(max_len=120),
                "slug": text(max_len=40, pattern=_SLUG),
                "status": one_of("active", "suspended", "deleting"),
                "created_at": DATE,
                "updated_at": DATE,
                "deleting_at": DATE,
            },
        ),
    ),
    CreateIndex("orgs", "slug_unique", (("slug", 1),), unique=True),
    CreateIndex("orgs", "status", (("status", 1),)),
    CreateCollection(
        "users",
        validator(
            ["email", "email_lc", "status", "created_at"],
            {
                "email": text(max_len=254),
                "email_lc": text(max_len=254),
                "name": text(max_len=120),
                # Optional: people sign in with Google. When present it must be a scrypt hash.
                "password_hash": text(
                    max_len=512,
                    pattern=r"^scrypt\$[0-9]+\$[0-9]+\$[0-9]+\$[A-Za-z0-9_-]+\$[A-Za-z0-9_-]+$",
                ),
                "google_sub": text(max_len=64, pattern="^[0-9A-Za-z._-]+$"),
                "picture_url": text(max_len=2048, pattern="^https://"),
                "status": one_of("active", "disabled"),
                "failed_logins": COUNT,
                "locked_until": maybe(DATE),
                "last_login_at": maybe(DATE),
                "created_at": DATE,
                "updated_at": DATE,
            },
            {"$expr": {"$eq": ["$email_lc", {"$toLower": "$email"}]}},
        ),
    ),
    CreateIndex("users", "email_lc_unique", (("email_lc", 1),), unique=True),
    # One user per Google account, enforced by the database for the users that have one.
    CreateIndex(
        "users",
        "google_sub_unique",
        (("google_sub", 1),),
        unique=True,
        partial={"google_sub": {"$type": "string"}},
    ),
    CreateCollection(
        "auth_tokens",
        {
            "$jsonSchema": {
                "bsonType": "object",
                "required": ["_id", "user_id", "kind", "created_at", "expires_at"],
                "properties": {
                    "_id": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                    "user_id": ID,
                    "kind": one_of("dashboard"),
                    "created_at": DATE,
                    "expires_at": DATE,
                    "last_used_at": DATE,
                },
            }
        },
    ),
    CreateIndex("auth_tokens", "user_id", (("user_id", 1),)),
    CreateIndex("auth_tokens", "expires_ttl", (("expires_at", 1),), expire_after_seconds=0),
    CreateCollection(
        "memberships",
        validator(
            ["org_id", "user_id", "role", "created_at"],
            {
                "org_id": ID,
                "user_id": ID,
                "role": one_of("owner", "admin", "member", "viewer"),
                "created_at": DATE,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex("memberships", "org_user_unique", (("org_id", 1), ("user_id", 1)), unique=True),
    CreateIndex("memberships", "user", (("user_id", 1),)),
    CreateCollection(
        "invites",
        validator(
            ["org_id", "email_lc", "role", "token_hash", "status", "created_at", "expires_at"],
            {
                "org_id": ID,
                "email_lc": text(max_len=254),
                "role": one_of("owner", "admin", "member", "viewer"),
                "token_hash": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                "status": one_of("pending", "accepted", "revoked"),
                "invited_by": ID,
                "accepted_by": ID,
                "created_at": DATE,
                "expires_at": DATE,
                "accepted_at": DATE,
            },
        ),
    ),
    CreateIndex("invites", "token_hash_unique", (("token_hash", 1),), unique=True),
    CreateIndex("invites", "org_email", (("org_id", 1), ("email_lc", 1), ("status", 1))),
    # --- projects and their SDK keys ------------------------------------------------------------
    CreateCollection(
        "projects",
        validator(
            [
                "org_id",
                "name",
                "slug",
                "status",
                "allowed_origins",
                "review_required",
                "created_at",
            ],
            {
                "org_id": ID,
                "name": text(max_len=120),
                "slug": text(max_len=40, pattern=_SLUG),
                "status": one_of("active", "suspended", "deleting"),
                "allowed_origins": strings(max_items=50, max_len=253),
                "review_required": BOOL,
                "sink": maybe(
                    {
                        "bsonType": "object",
                        "required": ["kind"],
                        "properties": {
                            "kind": text(max_len=32),
                            "options": OBJECT,
                            # Fernet token (app/tenancy/secretbox.py); never plaintext.
                            "secret_enc": text(max_len=4096, pattern=r"^v[0-9]+:"),
                        },
                    }
                ),
                "limits": {
                    "bsonType": "object",
                    "properties": {
                        "max_session_seconds": {"bsonType": ["int", "long"], "minimum": 1},
                        "max_sessions_per_hour": COUNT,
                        "max_sessions_per_month": COUNT,
                        "max_sessions_per_ip_hour": COUNT,
                    },
                },
                "created_at": DATE,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex("projects", "org_slug_unique", (("org_id", 1), ("slug", 1)), unique=True),
    CreateIndex(
        "projects",
        "active_origins",
        (("allowed_origins", 1),),
        partial={"status": "active"},
    ),
    CreateCollection(
        "project_keys",
        validator(
            ["org_id", "project_id", "public_key", "status", "created_at"],
            {
                "org_id": ID,
                "project_id": ID,
                "public_key": text(max_len=67, pattern=_PUBLIC_KEY),
                "label": text(max_len=80),
                "status": one_of("active", "revoked"),
                "created_at": DATE,
                "revoked_at": DATE,
                "last_used_at": DATE,
            },
        ),
    ),
    CreateIndex("project_keys", "public_key_unique", (("public_key", 1),), unique=True),
    CreateIndex("project_keys", "org_project", (("org_id", 1), ("project_id", 1))),
    # --- recordings -----------------------------------------------------------------------------
    CreateCollection(
        "sessions",
        validator(
            [
                "org_id",
                "project_id",
                "prefix",
                "session_token_hash",
                "status",
                "started_at",
                "deadline_at",
            ],
            {
                "org_id": ID,
                "project_id": ID,
                "prefix": text(max_len=200),
                "session_token_hash": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                "status": one_of("active", "ended", "abandoned", "cancelled"),
                "started_at": DATE,
                "deadline_at": DATE,
                "ended_at": maybe(DATE),
                "cancelled_at": maybe(DATE),
                "ticket_status": maybe(one_of(*TICKET_STATUSES)),
                "transcript": {"bsonType": "array"},
            },
            # The storage prefix is the tenant boundary in object storage: every key for this
            # session starts with it, so it must be exactly {org_id}/{project_id}/{session_id}.
            {
                "$expr": {
                    "$eq": ["$prefix", {"$concat": ["$org_id", "/", "$project_id", "/", "$_id"]}]
                }
            },
        ),
    ),
    CreateIndex(
        "sessions",
        "project_started",
        (("org_id", 1), ("project_id", 1), ("started_at", -1)),
    ),
    CreateIndex(
        "sessions",
        "org_ticket_status",
        (("org_id", 1), ("ticket_status", 1), ("ended_at", 1)),
    ),
    CreateIndex("sessions", "ticket_queue", (("ticket_status", 1), ("ended_at", 1))),
    CreateIndex(
        "sessions",
        "active_deadline",
        (("deadline_at", 1),),
        partial={"status": "active"},
    ),
    CreateCollection(
        "usage_counters",
        validator(
            ["org_id", "project_id", "kind", "bucket", "subject", "count", "expires_at"],
            {
                # Not an ID: the `_id` below is the four parts joined by colons, which ID forbids.
                # project_id, kind and bucket cannot contain a colon, so the join is unambiguous.
                "_id": text(max_len=200),
                "org_id": ID,
                "project_id": ID,
                "kind": one_of("session_hour", "session_month", "ip_hour"),
                "bucket": text(max_len=32, pattern="^[A-Za-z0-9]+$"),
                "subject": text(max_len=64, min_len=0, pattern="^[A-Za-z0-9_.:-]*$"),
                "count": COUNT,
                "expires_at": DATE,
            },
            # One counter per (kind, bucket, subject): the _id says which, so an upsert on the _id
            # is race-free and a counter can never be filed under a different bucket.
            {
                "$expr": {
                    "$eq": [
                        "$_id",
                        {"$concat": ["$project_id", ":", "$kind", ":", "$bucket", ":", "$subject"]},
                    ]
                }
            },
        ),
    ),
    CreateIndex("usage_counters", "expires_ttl", (("expires_at", 1),), expire_after_seconds=0),
    CreateIndex("usage_counters", "org_project", (("org_id", 1), ("project_id", 1))),
    # --- audit ----------------------------------------------------------------------------------
    CreateCollection(
        "audit_events",
        validator(
            ["org_id", "actor", "action", "at"],
            {
                "org_id": ID,
                "project_id": ID,
                "actor": {
                    "bsonType": "object",
                    "required": ["type", "id"],
                    "properties": {
                        "type": one_of("user", "operator", "system", "sdk"),
                        "id": text(max_len=128),
                    },
                },
                "action": text(max_len=64, pattern=_ACTION),
                "target": OBJECT,
                "meta": OBJECT,
                "at": DATE,
            },
        ),
    ),
    CreateIndex("audit_events", "org_at", (("org_id", 1), ("at", -1))),
    CreateIndex("audit_events", "org_project_at", (("org_id", 1), ("project_id", 1), ("at", -1))),
)

MIGRATION = Migration("0001", "init", STEPS)
