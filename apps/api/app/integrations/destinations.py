"""
What a destination row holds, how a secret is sealed, and the shape the dashboard sees. A destination is one
project's place for reports: a webhook (its signing secret is sealed on the row) or the team or repository a
connection (app/integrations/connections.py) sends to.
"""

from collections.abc import Mapping
from typing import Any, Final

from ..tenancy.secretbox import SecretBox

# Data-layer secret fields (app/db/specs.py): hidden from every read that does not name them.
SECRETS: Final = ("secret_enc", "refresh_enc", "previous_secret_enc")
MAX_PER_PROJECT: Final = 10
# Deliveries per destination per minute. GitHub's secondary limit for content creation is 80/min.
# Slack asks for about one message a second to a webhook.
RATE_PER_MINUTE: Final = {"linear": 60, "github": 30, "webhook": 120, "slack": 30}


def context(row: Mapping[str, Any], purpose: str) -> str:
    """What a secret is bound to: its project's destination, or its organisation's connection."""
    where = (
        f"{row['org_id']}/{row['project_id']}"
        if "project_id" in row
        else f"{row['org_id']}/connection"
    )
    return f"{where}/{row['_id']}/{purpose}"


def seal(box: SecretBox, row: Mapping[str, Any], purpose: str, secret: str) -> str:
    return box.seal(secret, context=context(row, purpose))


def open_(box: SecretBox, row: Mapping[str, Any], field: str, purpose: str) -> str | None:
    sealed = row.get(field)
    return box.open(sealed, context=context(row, purpose)) if sealed else None


def storable(row: dict[str, Any]) -> dict[str, Any]:
    """The scoped view supplies org_id and project_id itself; the row carries them only for sealing."""
    return {k: v for k, v in row.items() if k not in ("org_id", "project_id")}


def view(row: dict[str, Any], connection: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """
    Never a secret: `account` is who it is connected as (a webhook's host, or the connection's account),
    `config` what the admin picked. A connection the provider refused makes its destinations `error`.
    """
    config = dict(row.get("config") or {})
    health = row.get("health") or {}
    status = row["status"]
    if connection is not None and connection["status"] == "error" and status != "setup":
        status = "error"
    return {
        "id": row["_id"],
        "kind": row["kind"],
        "status": status,
        "auth": row["auth"],
        "account": (connection or row).get("account") or {},
        "connection": connection,
        "config": config,
        "health": {
            "failures": health.get("failures", 0),
            "openUntil": health.get("open_until"),
            "lastError": health.get("last_error"),
            "lastErrorAt": health.get("last_error_at"),
            "lastOkAt": health.get("last_ok_at"),
            "lastTest": health.get("last_test"),
        },
        "previousSecretUntil": row.get("previous_secret_until"),
        "createdAt": row["created_at"],
        "updatedAt": row.get("updated_at"),
    }


def delivery_view(row: dict[str, Any]) -> dict[str, Any]:
    # A test is stored like any delivery (so it sits in the log), but what was sent was a `ping`, about no session.
    test = bool(row.get("test"))
    return {
        "id": row["_id"],
        "destinationId": row["destination_id"],
        "kind": row["kind"],
        "sessionId": None if test else row["session_id"],
        "event": "ping" if test else row["event"],
        "eventId": row["event_id"],
        "status": row["status"],
        "attempts": row["attempts"],
        "maxAttempts": row["max_attempts"],
        "nextAttemptAt": row.get("next_attempt_at") if row["status"] == "pending" else None,
        "lastError": row.get("last_error"),
        "lastCode": row.get("last_code"),
        "lastLatencyMs": row.get("last_latency_ms"),
        "externalId": row.get("external_id"),
        "externalUrl": row.get("external_url"),
        "createdAt": row["created_at"],
        "updatedAt": row.get("updated_at"),
        # A "Send test event" or "Test connection": in the log so it can be seen, never retried.
        "test": test,
    }
