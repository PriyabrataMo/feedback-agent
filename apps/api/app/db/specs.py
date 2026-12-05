"""
What each collection is and who may touch it. The data layer (scoped.py) reads this table, so the
tenancy rules live in one place and a new collection cannot be used until it is declared here.

Kinds:
  SELF      the `orgs` collection: a tenant's own row, addressed by `_id == org_id`.
  ORG       rows owned by one organisation (carry `org_id`).
  PROJECT   rows owned by one project (carry `org_id` and `project_id`). An OrgScope may read and
            update them across the org's projects; only a ProjectScope may create them.
  IDENTITY  global identity rows (users, auth tokens) that belong to no tenant. Reachable only by
            keyed lookup, never by scan.
  INTERNAL  bookkeeping owned by app/db itself (schema_migrations).
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

# Every tenant id (org, project, session, ...) is a path segment in object-storage keys and a value
# in queries, so the shape is deliberately narrow: no slash, dot, dollar or whitespace. The
# $jsonSchema validators in app/migrations enforce the same pattern inside MongoDB.
ID_PATTERN: Final = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
ID_RE: Final = re.compile(ID_PATTERN)


class Kind(StrEnum):
    SELF = "self"
    ORG = "org"
    PROJECT = "project"
    IDENTITY = "identity"
    INTERNAL = "internal"


# Fields that carry tenancy. No update may ever change them, and no scoped caller may supply them.
TENANT_FIELDS: Final = frozenset({"org_id", "project_id"})


@dataclass(frozen=True, slots=True)
class CollectionSpec:
    name: str
    kind: Kind
    # Fields (besides `_id` and the tenant fields) that no update may change after insert.
    immutable: frozenset[str] = frozenset()
    # True: documents can be inserted and read, never updated or deleted through the data layer.
    append_only: bool = False
    # IDENTITY only: a filter must equal-match one of these keys with a string (a keyed lookup).
    lookup_keys: tuple[str, ...] = ()
    # ORG kinds only: rows may also carry `project_id`, and a ProjectScope sees (and writes) only its
    # own project's rows. Without this a ProjectScope cannot touch an ORG collection at all.
    project_aware: bool = False
    # Dotted paths that reads hide unless the caller names them in `reveal=`. This makes "secrets are
    # write-only" a property of the data layer: an API response built from a plain read cannot leak one.
    # A filter may match one only by an exact string (that is how a token hash is looked up), never
    # with a range or a pattern, and it cannot be sorted on: otherwise a query could read it bit by bit.
    secret_fields: frozenset[str] = frozenset()
    # Fields only a system purpose may change (system_access.py). A tenant's scope can read them but
    # never write them, so an org admin cannot lift a suspension the operator placed on their org.
    system_only: frozenset[str] = frozenset()


def _spec(
    name: str,
    kind: Kind,
    *,
    immutable: tuple[str, ...] = (),
    append_only: bool = False,
    lookup_keys: tuple[str, ...] = (),
    project_aware: bool = False,
    secret_fields: tuple[str, ...] = (),
    system_only: tuple[str, ...] = (),
) -> CollectionSpec:
    return CollectionSpec(
        name,
        kind,
        immutable=frozenset(immutable),
        append_only=append_only,
        lookup_keys=lookup_keys,
        project_aware=project_aware,
        secret_fields=frozenset(secret_fields),
        system_only=frozenset(system_only),
    )


SPECS: Final[dict[str, CollectionSpec]] = {
    s.name: s
    for s in (
        # The plan and its overrides are the operator's (`python -m app.cli plan-set`), like the status.
        _spec(
            "orgs",
            Kind.SELF,
            immutable=("created_at",),
            system_only=("status", "deleting_at", "plan_id", "plan_overrides"),
        ),
        _spec("memberships", Kind.ORG, immutable=("user_id", "created_at")),
        _spec("projects", Kind.ORG, immutable=("created_at",), secret_fields=("sink.secret_enc",)),
        _spec(
            "invites",
            Kind.ORG,
            immutable=("token_hash", "email_lc", "role", "created_at", "expires_at"),
            secret_fields=("token_hash",),
        ),
        _spec("audit_events", Kind.ORG, append_only=True, project_aware=True),
        # The outbox for email. The sealed link is hidden from reads; only the mail worker reveals it.
        _spec(
            "email_jobs",
            Kind.ORG,
            immutable=("kind", "key", "invite_id", "to", "created_at"),
            secret_fields=("token_enc",),
        ),
        # The rest of the worker's work: finalise a recording, expire old sessions, purge a deleted org.
        # A job is org-wide, or a project's when it is about one of its sessions.
        _spec("jobs", Kind.ORG, immutable=("kind", "key", "created_at"), project_aware=True),
        # A token's secret is only ever matched by its hash (the `api_token_lookup` door), never read.
        _spec(
            "api_tokens",
            Kind.ORG,
            immutable=("user_id", "token_hash", "scopes", "created_at", "expires_at"),
            secret_fields=("token_hash",),
        ),
        _spec("idempotency_keys", Kind.ORG, immutable=("fingerprint", "created_at")),
        # Named filters over the sessions list, one person's or the whole organisation's (app/tenancy/views.py).
        _spec("saved_views", Kind.ORG, immutable=("owner_id", "created_at")),
        _spec("project_keys", Kind.PROJECT, immutable=("public_key", "created_at")),
        _spec(
            "sessions",
            Kind.PROJECT,
            immutable=("prefix", "session_token_hash", "started_at", "deadline_at"),
            secret_fields=("session_token_hash",),
        ),
        _spec(
            "destinations",
            Kind.PROJECT,
            immutable=("kind", "created_at"),
            secret_fields=("secret_enc", "refresh_enc", "previous_secret_enc"),
        ),
        _spec(
            "deliveries",
            Kind.PROJECT,
            immutable=(
                "session_id",
                "destination_id",
                "kind",
                "event",
                "event_id",
                "key",
                "created_at",
            ),
        ),
        # An org's connection to Linear or GitHub: who it is, and the sealed credentials every project's
        # destination of that kind sends through. Only the delivery worker and the checks reveal them.
        _spec(
            "connections",
            Kind.ORG,
            immutable=("kind", "auth", "created_at"),
            secret_fields=("secret_enc", "refresh_enc"),
        ),
        # Started from an org's settings (no project) or from a project's page (which it returns to).
        _spec(
            "oauth_states",
            Kind.ORG,
            immutable=("user_id", "provider", "expires_at"),
            project_aware=True,
        ),
        # A comment on a session, optionally pinned to a moment of its recording (app/tenancy/comments.py).
        _spec(
            "comments",
            Kind.ORG,
            immutable=("session_id", "author_id", "created_at"),
            project_aware=True,
        ),
        # Which emails one member wants from one organisation (app/notifications). One row per member.
        _spec("notification_prefs", Kind.ORG, immutable=("user_id",)),
        # What an org used, one row per fact, never changed (app/tenancy/usage.py). A correction is a new row.
        _spec(
            "usage_events",
            Kind.ORG,
            immutable=("kind", "quantity", "occurred_at", "period", "meta", "demo"),
            append_only=True,
            project_aware=True,
        ),
        # The sum of an org's usage events for one period, `_id` `<org>:<period>`, kept with each event.
        _spec("usage_periods", Kind.ORG, immutable=("period", "period_start", "period_end")),
        _spec(
            "usage_counters",
            Kind.PROJECT,
            immutable=("kind", "bucket", "subject", "expires_at"),
        ),
        _spec(
            "users",
            Kind.IDENTITY,
            immutable=("created_at",),
            lookup_keys=("_id", "email_lc", "google_sub"),
            secret_fields=("password_hash",),
        ),
        _spec(
            "auth_tokens",
            Kind.IDENTITY,
            immutable=("user_id", "created_at", "expires_at"),
            lookup_keys=("_id", "user_id"),
        ),
        # A terminal's request to sign in through a browser (app/tenancy/device_login.py). It exists before anyone
        # is known, so it belongs to no tenant: found by the hash of the device code (`_id`, the terminal's poll) or
        # of the short code a person types, never scanned. The new API token waits in it, sealed, until collected.
        _spec(
            "device_codes",
            Kind.IDENTITY,
            immutable=(
                "user_code_hash",
                "scopes",
                "client_name",
                "expires_in_days",
                "created_at",
                "expires_at",
            ),
            lookup_keys=("_id", "user_code_hash"),
            secret_fields=("token_enc", "user_code_hash"),
        ),
        # The plan catalog (app/tenancy/plans.py): no tenant's, read by its id.
        _spec("plans", Kind.IDENTITY, lookup_keys=("_id",)),
        _spec("schema_migrations", Kind.INTERNAL),
    )
}
