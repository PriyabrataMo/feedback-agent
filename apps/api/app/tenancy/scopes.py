"""
What an API token can be allowed to do. A scope is `<resource>:<read|write>`, and `write` implies `read` of the
same resource. A token never exceeds its creator: the scopes narrow what the creator's current role allows
(app/tenancy/dashboard_auth.py), they never widen it.
"""

from collections.abc import Collection
from typing import Final

from .errors import Invalid

SCOPES: Final[dict[str, str]] = {
    "org:read": "View the organisation.",
    "org:write": "Rename the organisation.",
    "projects:read": "View projects, their limits and allowed origins.",
    "projects:write": "Create projects; change names, limits, status and allowed origins.",
    "keys:read": "View SDK keys.",
    "keys:write": "Create and revoke SDK keys.",
    "members:read": "View members and pending invites.",
    "members:write": "Change roles, remove members, send and revoke invites.",
    "integrations:read": "View integrations and the delivery log.",
    "integrations:write": "Connect, change, test and remove integrations; retry deliveries and tickets.",
    "sessions:read": "View recorded sessions, replays, tickets, their facets and the trends.",
    "sessions:write": "Triage sessions (state, assignee, priority) and keep saved views of the sessions list.",
    "comments:read": "Read the comments on sessions.",
    "comments:write": "Comment on sessions and mention members; edit and delete your own comments.",
    "notifications:read": "View your own email notification preferences.",
    "notifications:write": "Change your own email notification preferences.",
    "audit:read": "Read the audit log.",
    "usage:read": "View the plan and the organisation's usage (owners and admins).",
}
MAX_SCOPES: Final = len(SCOPES)


def catalog() -> list[dict[str, str]]:
    return [{"name": name, "description": text} for name, text in SCOPES.items()]


def allows(granted: Collection[str], needed: str) -> bool:
    """Whether `granted` covers `needed`, counting `<x>:write` as `<x>:read` too."""
    if needed in granted:
        return True
    resource, _, action = needed.partition(":")
    return action == "read" and f"{resource}:write" in granted


def check_scopes(value: object) -> list[str]:
    """A request's scopes, validated: a non-empty list of known names. Returns them sorted, repeats dropped."""
    if not isinstance(value, list) or not value or len(value) > MAX_SCOPES * 2:
        raise Invalid("invalid_scopes")
    if any(not isinstance(item, str) or item not in SCOPES for item in value):
        raise Invalid("invalid_scopes")
    return sorted(set(value))
