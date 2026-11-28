"""
Comments on a session, and the members they mention.

A comment belongs to one session of one project and has one author. It may be pinned to a moment of the recording
(`at_ms`, from its start), which is what the player seeks to when the comment is clicked, and it may @mention members
(`mentions`, user ids). The browser sends the ids it picked from the member list: nothing is parsed out of the text,
so a name in the text means nothing to the server. Every mention must be a member of the org when it is written; a
person who leaves later simply stays on the comment.

Anyone who can see the session reads its comments and a member writes them. Only the author edits one. The author, or
an admin or owner at a browser (an API token acts as the person who made it, but never deletes someone else's words),
deletes it. A comment goes with its session (app/tenancy/deletion.py, lifecycle.py) and with its project and org.

People are shown from the identity rows, so a comment keeps its author's name after they leave the org.
"""

import asyncio
import logging
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any, Final

from ..notifications import mention
from ..state import Services
from . import projects
from .dashboard_auth import Actor, OrgAccess
from .errors import Forbidden, Invalid, NotFound
from .ids import is_id, new_id
from .recordings import session_of
from .scope import ProjectScope

log = logging.getLogger("showbug.comments")

MAX_BODY: Final = 4000
MAX_MENTIONS: Final = 20
MAX_COMMENTS: Final = 500
# A recording is capped at ten minutes; this only keeps a typo from becoming a time nobody can reach.
MAX_AT_MS: Final = 3_600_000


# --- what a request may say -------------------------------------------------------------------------


def check_body(value: object) -> str:
    """The text, with its line breaks kept and its other control characters dropped; 1 to 4,000 characters."""
    allowed = {"minLength": 1, "maxLength": MAX_BODY}
    if not isinstance(value, str):
        raise Invalid("invalid_comment", field="body", allowed=allowed)
    text = "".join(
        ch for ch in value.replace("\r\n", "\n") if ch in "\n\t" or unicodedata.category(ch) != "Cc"
    ).strip()
    if not text or len(text) > MAX_BODY:
        raise Invalid("invalid_comment", field="body", allowed=allowed)
    return text


def check_at(value: object) -> int | None:
    """Milliseconds from the start of the recording, or None for a comment about the whole session."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_AT_MS:
        raise Invalid("invalid_time", field="atMs", allowed={"min": 0, "max": MAX_AT_MS})
    return value


async def check_mentions(services: Services, access: OrgAccess, value: object) -> list[str]:
    """The ids mentioned, without repeats; each must be a current member of this org."""
    bad = Invalid("invalid_mentions", field="mentions", allowed={"maxItems": MAX_MENTIONS})
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_MENTIONS or not all(map(is_id, value)):
        raise bad
    ids = list(dict.fromkeys(value))
    if not ids:
        return []
    rows = await (
        services.mongo.org(access.scope)
        .coll("memberships")
        .find({"user_id": {"$in": ids}}, limit=len(ids), projection={"user_id": 1})
    )
    if {row["user_id"] for row in rows} != set(ids):
        raise bad
    return ids


# --- reading ----------------------------------------------------------------------------------------


async def _scope(services: Services, access: OrgAccess, session_id: object) -> ProjectScope:
    """
    The project scope of a session of this org. A session of another org, one that is not there, and one whose
    project is being deleted are the same NotFound.
    """
    if not is_id(session_id):
        raise NotFound()
    row = await (
        services.mongo.org(access.scope)
        .coll("sessions")
        .find_one({"_id": session_id}, projection={"project_id": 1})
    )
    if row is None:
        raise NotFound()
    await projects.live_row(services, access, row["project_id"])
    return ProjectScope(access.scope.org_id, row["project_id"])


async def _people(services: Services, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Name, email and picture of each person, one lookup each, together. A person who is gone has no name."""
    unique = list(dict.fromkeys(ids))
    users = services.mongo.identity().coll("users")
    found = await asyncio.gather(*(users.find_one({"_id": user_id}) for user_id in unique))
    return {
        user_id: {
            "userId": user_id,
            "name": user.get("name") if user else None,
            "email": user["email"] if user else None,
            "pictureUrl": user.get("picture_url") if user else None,
        }
        for user_id, user in zip(unique, found, strict=True)
    }


def _view(row: Mapping[str, Any], people: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": row["_id"],
        "sessionId": row["session_id"],
        "projectId": row["project_id"],
        "author": people[row["author_id"]],
        "body": row["body"],
        "atMs": row.get("at_ms"),
        "mentions": [
            {k: people[user_id][k] for k in ("userId", "name", "email")}
            for user_id in row.get("mentions") or []
        ],
        "createdAt": row["created_at"],
        "editedAt": row.get("edited_at"),
    }


async def _views(services: Services, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    people = await _people(
        services,
        [row["author_id"] for row in rows] + [m for row in rows for m in row.get("mentions") or []],
    )
    return [_view(row, people) for row in rows]


async def list_comments(
    services: Services, access: OrgAccess, session_id: object
) -> list[dict[str, Any]]:
    await _scope(services, access, session_id)
    rows = await (
        services.mongo.org(access.scope)
        .coll("comments")
        .find(
            {"session_id": session_id},
            limit=MAX_COMMENTS,
            sort=[("created_at", 1), ("_id", 1)],
        )
    )
    return await _views(services, rows)


# --- writing ----------------------------------------------------------------------------------------


async def _tell(
    services: Services,
    scope: ProjectScope,
    actor: Actor,
    row: Mapping[str, Any],
    user_ids: list[str],
) -> None:
    """Email the people newly mentioned. The comment is already saved: a failure here is logged, never raised."""
    if not (named := [u for u in user_ids if u != actor.user_id]):
        return
    try:
        found = await (
            services.mongo.project(scope).coll("sessions").find_one({"_id": row["session_id"]})
        )
        if found is None:
            return
        await mention(
            services,
            scope,
            session=session_of(found),
            comment={**row, "org_id": scope.org_id, "project_id": scope.project_id},
            author=actor,
            user_ids=named,
        )
    except Exception:
        log.exception("could not notify the people mentioned in %s", row["_id"])


async def create(
    services: Services, actor: Actor, access: OrgAccess, session_id: object, body: Mapping[str, Any]
) -> dict[str, Any]:
    scope = await _scope(services, access, session_id)
    text = check_body(body.get("body"))
    at_ms = check_at(body.get("atMs"))
    mentions = await check_mentions(services, access, body.get("mentions"))
    row = {
        "_id": new_id("cmt"),
        "session_id": session_id,
        "author_id": actor.user_id,
        "body": text,
        "at_ms": at_ms,
        "mentions": mentions,
        "created_at": services.clock.now(),
    }
    await services.mongo.project(scope).coll("comments").insert_one(row)
    await _tell(services, scope, actor, row, mentions)
    (view,) = await _views(services, [{**row, "project_id": scope.project_id}])
    return view


async def _own(
    services: Services, access: OrgAccess, session_id: object, comment_id: object
) -> tuple[ProjectScope, dict[str, Any]]:
    scope = await _scope(services, access, session_id)
    if not is_id(comment_id):
        raise NotFound()
    row = await (
        services.mongo.org(access.scope)
        .coll("comments")
        .find_one({"_id": comment_id, "session_id": session_id})
    )
    if row is None:
        raise NotFound()
    return scope, row


async def update(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    session_id: object,
    comment_id: object,
    patch: Mapping[str, Any],
) -> dict[str, Any]:
    scope, row = await _own(services, access, session_id, comment_id)
    if row["author_id"] != actor.user_id:
        raise Forbidden()
    if not patch or set(patch) - {"body", "mentions"}:
        raise Invalid()
    fields: dict[str, Any] = {}
    if "body" in patch:
        fields["body"] = check_body(patch["body"])
    if "mentions" in patch:
        fields["mentions"] = await check_mentions(services, access, patch["mentions"])
    before = list(row.get("mentions") or [])
    changed = {k: v for k, v in fields.items() if v != (row["body"] if k == "body" else before)}
    if changed:
        fields["edited_at"] = services.clock.now()
        res = await (
            services.mongo.org(access.scope)
            .coll("comments")
            .update_one({"_id": row["_id"]}, {"$set": fields})
        )
        if res.matched == 0:
            raise NotFound()  # deleted while this was being checked
        row = {**row, **fields}
        await _tell(
            services, scope, actor, row, [u for u in fields.get("mentions", []) if u not in before]
        )
    (view,) = await _views(services, [row])
    return view


async def delete(
    services: Services, actor: Actor, access: OrgAccess, session_id: object, comment_id: object
) -> None:
    _, row = await _own(services, access, session_id, comment_id)
    if row["author_id"] != actor.user_id and not (access.can("admin") and actor.api_token is None):
        raise Forbidden()
    await services.mongo.org(access.scope).coll("comments").delete_one({"_id": row["_id"]})
