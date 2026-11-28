"""
0007: connections. A Linear workspace or a GitHub installation is connected once per organisation (`connections`,
which holds the sealed credentials) and each project's destination refers to it (`destinations.connection_id`)
and picks only the team or repository and the labels. Webhooks stay on the destination.

This is the expand half of expand and contract, so the build that is still running keeps working: the new
collection and the optional `connection_id` are only added, and every legacy destination keeps its own sealed
credentials where it has them. The backfill gives each Linear and GitHub destination a connection of its own
(the secrets re-sealed to the connection, so they are bound to it), and it can be run again. The contract half is
a later migration, once no build reads the old fields: run this backfill once more to catch a destination the old
build made meanwhile, then `$unset` `secret_enc`, `refresh_enc` and `token_expires_at` from Linear and GitHub
destinations and require `connection_id` on them.

OAuth states may now start from an organisation's settings with no project, so `project_id` is no longer required.
"""

import asyncio
import copy
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from ..ddl import Backfill, CreateCollection, CreateIndex
from ..migrate import Migration
from ..scoped import Database
from . import m0002_integrations as m2
from .m0001_init import DATE, ID, OBJECT, maybe, one_of, text, validator

log = logging.getLogger("app.db.migrations")

_SEALED = text(max_len=8192, pattern=r"^v[0-9]+:")
_LEGACY_SECRETS = (("secret_enc", "token"), ("refresh_enc", "refresh"))


def _legacy(name: str) -> CreateCollection:
    return next(s for s in m2.STEPS if isinstance(s, CreateCollection) and s.name == name)


def _destinations() -> CreateCollection:
    schema = copy.deepcopy(dict(_legacy("destinations").validator))
    schema["$jsonSchema"]["properties"]["connection_id"] = ID
    return CreateCollection("destinations", schema)


def _oauth_states() -> CreateCollection:
    schema = copy.deepcopy(dict(_legacy("oauth_states").validator))
    schema["$jsonSchema"]["required"].remove("project_id")
    return CreateCollection("oauth_states", schema)


def _secret_box() -> Any:
    """The same box the app seals with: its key is in the environment, which reading blocks on."""
    from ...config import Settings
    from ...tenancy.secretbox import SecretBox

    return SecretBox.from_settings(Settings.from_env())


async def _adopt(db: Database) -> None:
    """Each Linear and GitHub destination that has no connection yet gets one of its own."""
    legacy = db["destinations"].find(
        {"kind": {"$in": ["linear", "github"]}, "connection_id": {"$exists": False}}
    )
    box: Any = None
    now = datetime.now(UTC)
    async for dest in legacy:
        org, project = dest["org_id"], dest["project_id"]
        connection_id = "con_" + hashlib.sha256(dest["_id"].encode()).hexdigest()[:16]
        health = dest.get("health") or {}
        failed = dest.get("status") == "error"
        connection = {
            "_id": connection_id,
            "org_id": org,
            "kind": dest["kind"],
            "auth": dest["auth"],
            "status": "error" if failed else "active",
            "account": dest.get("account") or {},
            "config": {
                k: v for k, v in (dest.get("config") or {}).items() if k == "installation_id"
            },
            "health": {
                k: health[k] for k in ("last_error", "last_error_at", "last_ok_at") if k in health
            },
            "created_at": dest["created_at"],
            "updated_at": now,
        }
        if dest.get("created_by"):
            connection["created_by"] = dest["created_by"]
        if dest.get("token_expires_at"):
            connection["token_expires_at"] = dest["token_expires_at"]
        try:
            if any(dest.get(field) for field, _ in _LEGACY_SECRETS):
                if (
                    box is None
                ):  # only when something has to be re-sealed: an empty database needs no key
                    box = await asyncio.to_thread(_secret_box)
                for field, purpose in _LEGACY_SECRETS:
                    if dest.get(field):
                        plain = box.open(
                            dest[field], context=f"{org}/{project}/{dest['_id']}/{purpose}"
                        )
                        connection[field] = box.seal(
                            plain, context=f"{org}/connection/{connection_id}/{purpose}"
                        )
        except (
            Exception
        ) as exc:  # a secret nobody can open stays with its destination, to be connected again
            log.warning("destination %s not adopted: %s", dest["_id"], type(exc).__name__)
            continue
        await db["connections"].update_one(
            {"_id": connection_id}, {"$setOnInsert": connection}, upsert=True
        )
        ready = bool(
            (dest.get("config") or {}).get("team_id") or (dest.get("config") or {}).get("repo")
        )
        await db["destinations"].update_one(
            {"_id": dest["_id"], "connection_id": {"$exists": False}},
            {
                "$set": {
                    "connection_id": connection_id,
                    # An error belongs to the connection now; the destination is what it was set up to be.
                    **({"status": "active" if ready else "setup"} if failed else {}),
                }
            },
        )


STEPS = (
    CreateCollection(
        "connections",
        validator(
            ["org_id", "kind", "auth", "status", "created_at"],
            {
                "org_id": ID,
                "kind": one_of("linear", "github"),
                "auth": one_of("oauth", "api_key", "app", "pat"),
                "status": one_of("active", "error"),
                "account": OBJECT,
                "config": OBJECT,
                "secret_enc": _SEALED,
                "refresh_enc": maybe(_SEALED),
                "token_expires_at": maybe(DATE),
                "health": OBJECT,
                "created_by": ID,
                "created_at": DATE,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex("connections", "org_kind", (("org_id", 1), ("kind", 1))),
    CreateIndex(
        "connections",
        "github_installation",
        (("config.installation_id", 1),),
        partial={"kind": "github"},
    ),
    _destinations(),
    CreateIndex(
        "destinations",
        "connection",
        (("connection_id", 1),),
        partial={"connection_id": {"$type": "string"}},
    ),
    _oauth_states(),
    Backfill("connections_from_destinations", _adopt),
)

MIGRATION = Migration("0007", "connections", STEPS)
