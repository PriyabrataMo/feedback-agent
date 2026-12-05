"""
Organisations, their members and their invites: the control plane's "who" (docs/platform-plan.md).

An org is created by the user who becomes its first owner. People join by invite: a link, valid for a
week, that is emailed to them (app/mail) and that only the invited address can accept. Roles are ordered (viewer < member < admin < owner);
admins manage people and projects, and only owners may make or unmake owners. An org always has an
owner: the last one cannot be demoted or removed.

Every change here writes an audit event in the same transaction.
"""

import asyncio
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import DuplicateKey, Tx
from ..mail import jobs as mail_jobs
from ..mail.invite import link
from ..state import Services
from . import audit, tokens
from .accounts import check_email, check_name, email_key
from .dashboard_auth import ROLES, Actor, OrgAccess, Role, rank
from .errors import Conflict, Forbidden, Invalid, NotFound
from .ids import is_id, new_id, slugify, with_suffix
from .scope import OrgScope

MAX_ORGS_PER_USER: Final = 20
MAX_MEMBERS: Final = 200
MAX_PENDING_INVITES: Final = 100
INVITE_LIFETIME: Final = timedelta(days=7)
ACCEPTED_SHOWN: Final = timedelta(
    days=7
)  # how long the Members page keeps listing an accepted invite
_SLUG_ATTEMPTS: Final = 5


def org_view(org: dict[str, Any], role: Role) -> dict[str, Any]:
    return {
        "id": org["_id"],
        "name": org["name"],
        "slug": org["slug"],
        "status": org["status"],
        "role": role,
        "createdAt": org["created_at"],
    }


def check_role(value: object) -> Role:
    if value not in ROLES:
        raise Invalid("invalid_role")
    return value


# --- organisations ----------------------------------------------------------------------------------


async def create_org(services: Services, actor: Actor, name: object) -> dict[str, Any]:
    title = check_name(name)
    mine = await (
        services.mongo.system("my_memberships")
        .coll("memberships")
        .find({"user_id": actor.user_id}, limit=MAX_ORGS_PER_USER + 1, projection={"_id": 1})
    )
    if len(mine) >= MAX_ORGS_PER_USER:
        raise Conflict("org_limit")
    now = services.clock.now()
    org_id = new_id("org")
    base = slugify(title)
    slug = base
    for _ in range(_SLUG_ATTEMPTS):
        org = {
            "_id": org_id,
            "name": title,
            "slug": slug,
            "status": "active",
            "created_at": now,
            "updated_at": now,
        }

        async def body(tx: Tx, org: dict[str, Any] = org) -> None:
            await tx.system("provision_org").coll("orgs").insert_one(org)
            scope = OrgScope(org_id)
            await (
                tx.org(scope)
                .coll("memberships")
                .insert_one(
                    {
                        "_id": new_id("mem"),
                        "user_id": actor.user_id,
                        "role": "owner",
                        "created_at": now,
                        "updated_at": now,
                    }
                )
            )
            await audit.record(
                tx,
                scope,
                actor_id=actor.user_id,
                action="org.created",
                at=now,
                meta={"name": title},
            )

        try:
            await services.mongo.transaction(body)
        except DuplicateKey:
            slug = with_suffix(base)
            continue
        return org_view(org, "owner")
    raise Conflict("slug_taken")


async def rename_org(
    services: Services, actor: Actor, access: OrgAccess, name: object
) -> dict[str, Any]:
    title = check_name(name)
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        await (
            tx.org(access.scope)
            .coll("orgs")
            .update_one({}, {"$set": {"name": title, "updated_at": now}})
        )
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="org.renamed",
            at=now,
            meta={"name": title},
        )

    await services.mongo.transaction(body)
    return org_view({**access.org, "name": title}, access.role)


# --- members ----------------------------------------------------------------------------------------


async def list_members(services: Services, access: OrgAccess) -> list[dict[str, Any]]:
    rows = await (
        services.mongo.org(access.scope)
        .coll("memberships")
        .find({}, limit=MAX_MEMBERS, sort=[("created_at", 1)])
    )
    users = services.mongo.identity().coll("users")
    # One round trip for all the people, not one each.
    found = await asyncio.gather(*(users.find_one({"_id": row["user_id"]}) for row in rows))
    members: list[dict[str, Any]] = []
    for row, user in zip(rows, found, strict=True):
        members.append(
            {
                "userId": row["user_id"],
                "role": row["role"],
                "email": user["email"] if user else None,
                "name": user.get("name") if user else None,
                "pictureUrl": user.get("picture_url") if user else None,
                "joinedAt": row["created_at"],
            }
        )
    return members


async def _owners(tx: Tx, scope: OrgScope, now: datetime) -> int:
    """
    How many owners the org has. Also writes the org row, so two transactions that each take a
    different owner away conflict, and the second one is re-run and sees the first.
    """
    await tx.org(scope).coll("orgs").update_one({}, {"$set": {"updated_at": now}})
    return await tx.org(scope).coll("memberships").count({"role": "owner"})


def _may_manage(actor: Actor, access: OrgAccess, target_role: str, new_role: str | None) -> None:
    """Admins manage non-owners; anything that touches ownership needs an owner."""
    if not access.can("admin"):
        raise Forbidden()
    touches_owner = target_role == "owner" or new_role == "owner"
    if touches_owner and access.role != "owner":
        raise Forbidden("owner_required")


async def change_role(
    services: Services, actor: Actor, access: OrgAccess, user_id: object, role: object
) -> dict[str, Any]:
    new_role = check_role(role)
    if not is_id(user_id):
        raise NotFound()
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        members = tx.org(access.scope).coll("memberships")
        target = await members.find_one({"user_id": user_id})
        if target is None:
            raise NotFound()
        _may_manage(actor, access, target["role"], new_role)
        if target["role"] == new_role:
            return
        if target["role"] == "owner" and await _owners(tx, access.scope, now) <= 1:
            raise Conflict("last_owner")
        await members.update_one(
            {"user_id": user_id}, {"$set": {"role": new_role, "updated_at": now}}
        )
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="member.role_changed",
            at=now,
            target={"user_id": user_id},
            meta={"from": target["role"], "to": new_role},
        )

    await services.mongo.transaction(body)
    return {"userId": user_id, "role": new_role}


async def remove_member(
    services: Services, actor: Actor, access: OrgAccess, user_id: object
) -> None:
    """Remove someone, or leave (anyone may remove themselves, except the last owner)."""
    if not is_id(user_id):
        raise NotFound()
    now = services.clock.now()
    leaving = user_id == actor.user_id

    async def body(tx: Tx) -> None:
        members = tx.org(access.scope).coll("memberships")
        target = await members.find_one({"user_id": user_id})
        if target is None:
            raise NotFound()
        if not leaving:
            _may_manage(actor, access, target["role"], None)
        elif target["role"] == "owner" and actor.api_token is not None:
            # A token never touches an owner, the one who made it included: an owner leaves at a browser.
            raise Forbidden("owner_required")
        if target["role"] == "owner" and await _owners(tx, access.scope, now) <= 1:
            raise Conflict("last_owner")
        await members.delete_one({"user_id": user_id})
        # Their tokens act as them: with the membership gone they could do nothing, but a token that
        # still reads "active" in the list would mislead. Revoke them with the person.
        revoked = (
            await tx.org(access.scope)
            .coll("api_tokens")
            .update_many(
                {"user_id": user_id, "status": "active"},
                {"$set": {"status": "revoked", "revoked_at": now, "revoked_by": actor.user_id}},
            )
        )
        # Their personal saved views nobody else can ever open; their shared ones stay for the team.
        await (
            tx.org(access.scope)
            .coll("saved_views")
            .delete_many({"owner_id": user_id, "shared": False})
        )
        # An assignee is a member or nobody. Their switches would come back if they were invited again.
        unassigned = (
            await tx.org(access.scope)
            .coll("sessions")
            .update_many({"assignee_id": user_id}, {"$set": {"assignee_id": None}})
        )
        await tx.org(access.scope).coll("notification_prefs").delete_many({"user_id": user_id})
        meta = {
            **({"tokens_revoked": revoked.modified} if revoked.modified else {}),
            **({"sessions_unassigned": unassigned.modified} if unassigned.modified else {}),
        }
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="member.left" if leaving else "member.removed",
            at=now,
            target={"user_id": user_id},
            meta=meta or None,
        )

    await services.mongo.transaction(body)


# --- invites ----------------------------------------------------------------------------------------


def _invite_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["_id"],
        "email": row["email_lc"],
        "role": row["role"],
        "status": row["status"],
        # queued -> sent | failed. Absent on an invite made before email existed.
        "emailStatus": row.get("email_status"),
        "createdAt": row["created_at"],
        "expiresAt": row["expires_at"],
    }


def invite_url(services: Services, token: str) -> str:
    return link(services.settings.dashboard_base_url, token)


async def list_invites(services: Services, access: OrgAccess) -> list[dict[str, Any]]:
    """Pending invites, and the ones accepted this past week, newest first."""
    now = services.clock.now()
    rows = await (
        services.mongo.org(access.scope)
        .coll("invites")
        .find(
            {
                "$or": [
                    {"status": "pending", "expires_at": {"$gt": now}},
                    {"status": "accepted", "accepted_at": {"$gt": now - ACCEPTED_SHOWN}},
                ]
            },
            limit=MAX_PENDING_INVITES,
            sort=[("created_at", -1)],
        )
    )
    return [_invite_view(row) for row in rows]


async def create_invite(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    email: object,
    role: object,
    *,
    action: str = "invite.created",
) -> dict[str, Any]:
    """
    Invite an address and queue the email that carries the link. The link is also returned, once, here, so
    the dashboard can offer it as a fallback; only its hash is stored. Inviting an address again replaces
    its earlier pending invite, so one address never has two live links. The invite and its email job are
    written in one transaction, so a send limit that refuses the email (RateLimited) refuses the invite too.
    """
    address = email_key(check_email(email))
    new_role = check_role(role)
    if new_role == "owner" and access.role != "owner":
        raise Forbidden("owner_required")
    now = services.clock.now()
    org = services.mongo.org(access.scope)
    existing = await services.mongo.identity().coll("users").find_one({"email_lc": address})
    if existing is not None and await org.coll("memberships").find_one(
        {"user_id": existing["_id"]}
    ):
        raise Conflict("already_member")
    pending = await org.coll("invites").count({"status": "pending", "expires_at": {"$gt": now}})
    if pending >= MAX_PENDING_INVITES:
        raise Conflict("invite_limit")
    token = tokens.new_token(tokens.INVITE)
    row = {
        "_id": new_id("inv"),
        "email_lc": address,
        "role": new_role,
        "token_hash": tokens.hash_token(token),
        "status": "pending",
        "email_status": "queued",
        "invited_by": actor.user_id,
        "created_at": now,
        "expires_at": now + INVITE_LIFETIME,
    }
    job = mail_jobs.invite_job(
        services.secrets,
        access.scope.org_id,
        row,
        token,
        org=access.org["name"],
        inviter=actor.name or actor.email,
        now=now,
    )

    async def body(tx: Tx) -> None:
        invites = tx.org(access.scope).coll("invites")
        await invites.update_many(
            {"email_lc": address, "status": "pending"}, {"$set": {"status": "revoked"}}
        )
        await invites.insert_one(row)
        await mail_jobs.enqueue(tx, access.scope, job, now)
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action=action,
            at=now,
            target={"invite_id": row["_id"]},
            meta={"email": address, "role": new_role},
        )

    await services.mongo.transaction(body)
    services.worker.wake()  # send it now, not at the worker's next poll
    return {**_invite_view(row), "token": token, "url": invite_url(services, token)}


async def resend_invite(
    services: Services, actor: Actor, access: OrgAccess, invite_id: object
) -> dict[str, Any]:
    """
    Email a pending invite again. Only the hash of a link is kept, so it cannot be sent twice: this makes a
    new invite (and so a new link and a new email job) for the same address and role, and the old link stops
    working. The send limits in app/mail/jobs.py apply.
    """
    if not is_id(invite_id):
        raise NotFound()
    old = (
        await services.mongo.org(access.scope)
        .coll("invites")
        .find_one({"_id": invite_id, "status": "pending"})
    )
    if old is None:
        raise NotFound()
    return await create_invite(
        services, actor, access, old["email_lc"], old["role"], action="invite.resent"
    )


async def renew_invite_link(
    services: Services, actor: Actor, access: OrgAccess, invite_id: object
) -> dict[str, Any]:
    """
    A new link for a pending invite, for an admin to send by hand. Only a link's hash is kept, so the one made
    earlier cannot be shown again. Like a resend, this replaces the invite with one for the same address, role
    and expiry, and the earlier link (the emailed one too) stops working; unlike it, nothing is emailed, so the
    send limits do not apply. An email still waiting to go out is dropped with the old invite (it would carry a
    dead link), and the new invite then says "link only".
    """
    if not is_id(invite_id):
        raise NotFound()
    now = services.clock.now()
    old = (
        await services.mongo.org(access.scope)
        .coll("invites")
        .find_one({"_id": invite_id, "status": "pending", "expires_at": {"$gt": now}})
    )
    if old is None:
        raise NotFound()
    if old["role"] == "owner" and access.role != "owner":
        raise Forbidden("owner_required")
    token = tokens.new_token(tokens.INVITE)
    kept = ("email_lc", "role", "invited_by", "created_at", "expires_at")
    row: dict[str, Any] = {k: old[k] for k in kept if k in old}
    row.update(_id=new_id("inv"), token_hash=tokens.hash_token(token), status="pending")
    if old.get("email_status") in ("sent", "failed"):
        row["email_status"] = old["email_status"]  # what became of the email still holds

    async def body(tx: Tx) -> None:
        invites = tx.org(access.scope).coll("invites")
        replaced = await invites.update_one(
            {"_id": invite_id, "status": "pending"}, {"$set": {"status": "revoked"}}
        )
        if replaced.matched == 0:
            raise NotFound()  # accepted or revoked meanwhile
        await invites.insert_one(row)
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="invite.link_renewed",
            at=now,
            target={"invite_id": row["_id"]},
            meta={"email": row["email_lc"], "replaces": invite_id},
        )

    await services.mongo.transaction(body)
    return {**_invite_view(row), "token": token, "url": invite_url(services, token)}


async def revoke_invite(
    services: Services, actor: Actor, access: OrgAccess, invite_id: object
) -> None:
    if not is_id(invite_id):
        raise NotFound()
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        result = (
            await tx.org(access.scope)
            .coll("invites")
            .update_one({"_id": invite_id, "status": "pending"}, {"$set": {"status": "revoked"}})
        )
        if result.matched == 0:
            raise NotFound()
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="invite.revoked",
            at=now,
            target={"invite_id": invite_id},
        )

    await services.mongo.transaction(body)


def _token_hash(token: object) -> str:
    if not tokens.well_formed(tokens.INVITE, token):
        raise NotFound()
    return tokens.hash_token(token)  # type: ignore[arg-type]


async def preview_invite(services: Services, token: object) -> dict[str, Any]:
    """What an invite link offers. The link itself is the credential, so no sign-in is needed to look."""
    system = services.mongo.system("invite_lookup")
    row = await system.coll("invites").find_one({"token_hash": _token_hash(token)})
    if row is None or row["status"] != "pending" or row["expires_at"] <= services.clock.now():
        raise NotFound()
    org = await system.coll("orgs").find_one({"_id": row["org_id"]})
    if org is None or org.get("status") != "active":
        raise NotFound()
    return {
        "orgId": org["_id"],
        "orgName": org["name"],
        "email": row["email_lc"],
        "role": row["role"],
        "expiresAt": row["expires_at"],
    }


async def accept_invite(services: Services, actor: Actor, token: object) -> dict[str, Any]:
    """
    Join the org an invite names. Only the invited address may accept: a forwarded link is useless to
    anyone else. The invite is consumed and the membership created in one transaction.
    """
    token_hash = _token_hash(token)
    now = services.clock.now()
    preview = await preview_invite(services, token)
    if email_key(actor.email) != preview["email"]:
        raise Forbidden("invite_email_mismatch")

    async def body(tx: Tx) -> dict[str, Any]:
        row = (
            await tx.system("invite_lookup")
            .coll("invites")
            .find_one_and_update(
                {"token_hash": token_hash, "status": "pending", "expires_at": {"$gt": now}},
                {"$set": {"status": "accepted", "accepted_by": actor.user_id, "accepted_at": now}},
            )
        )
        if row is None:
            raise NotFound()
        scope = OrgScope(row["org_id"])  # the consumed invite is the credential for this org
        members = tx.org(scope).coll("memberships")
        role: str = row["role"]
        current = await members.find_one({"user_id": actor.user_id})
        if current is not None:
            role = current["role"]  # already in: an invite never lowers or raises an existing role
        else:
            if await members.count({}) >= MAX_MEMBERS:
                raise Conflict("member_limit")
            await members.insert_one(
                {
                    "_id": new_id("mem"),
                    "user_id": actor.user_id,
                    "role": role,
                    "created_at": now,
                    "updated_at": now,
                }
            )
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            action="invite.accepted",
            at=now,
            target={"invite_id": row["_id"]},
        )
        return {"orgId": row["org_id"], "role": role}

    return await services.mongo.transaction(body)


__all__ = [
    "accept_invite",
    "change_role",
    "create_invite",
    "create_org",
    "list_invites",
    "list_members",
    "org_view",
    "preview_invite",
    "renew_invite_link",
    "rank",
    "remove_member",
    "rename_org",
    "resend_invite",
    "revoke_invite",
]
