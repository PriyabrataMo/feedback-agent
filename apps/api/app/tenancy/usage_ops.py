"""
The operator's usage commands (`python -m app.cli usage-…`, `plan-…`; docs/usage.md). They read every organisation
through the `operator_orgs` door and each one's usage through its own scope.
"""

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any, Final

from .. import cost
from ..db import Tx
from ..state import Services
from . import audit, plans, usage
from .ids import new_id
from .scope import OrgScope, ProjectScope

PAGE: Final = 200
_OPERATOR: Final[dict[str, Any]] = {
    "actor_id": "cli",
    "actor_type": "operator",
    "via": {"type": "operator", "id": "cli"},
}


async def all_orgs(services: Services, only: str | None = None) -> AsyncIterator[dict[str, Any]]:
    orgs = services.mongo.system("operator_orgs").coll("orgs")
    if only:
        if row := await orgs.find_one({"_id": only}):
            yield row
        return
    last = ""
    while True:
        rows = await orgs.find({"_id": {"$gt": last}}, limit=PAGE, sort=[("_id", 1)])
        for row in rows:
            yield row
        if len(rows) < PAGE:
            return
        last = rows[-1]["_id"]


def is_demo(org: Mapping[str, Any], period_row: Mapping[str, Any] | None) -> bool:
    """The public demo's org: its usage is marked so, and only it keeps its sessions for hours (demo-setup)."""
    return bool((period_row or {}).get("demo")) or org.get("retention_hours") is not None


# --- usage-report ----------------------------------------------------------------------------------------


async def report(
    services: Services, period: str, only: str | None = None, prices: cost.Prices | None = None
) -> list[dict[str, Any]]:
    """One row per organisation: plan, usage, estimated cost, cost per report and margin against the plan's price."""
    rows = []
    for org in [o async for o in all_orgs(services, only)]:
        scope = OrgScope(org["_id"])
        period_row = (await usage.period_rows(services.mongo, scope, [period])).get(period)
        used = usage.counters(period_row)
        plan = await plans.plan_for(services, org)
        estimate = cost.estimate(used, prices)
        rows.append(
            {
                "org_id": org["_id"],
                "name": org.get("name", ""),
                "status": org.get("status", ""),
                "demo": is_demo(org, period_row),
                "plan": plan["_id"],
                "price_usd": plan["price_usd"] or 0,
                "reports": used["reports"],
                "included": plan["reports_per_period"],
                "sessions": used["sessions"],
                "voice_minutes": round(used["voice_seconds"] / 60, 1),
                "storage_mb": round(used["storage_bytes"] / 1024**2, 1),
                "deliveries": used["deliveries"],
                "est_cost_usd": estimate["total"],
                "cost_per_report_usd": cost.per_report(estimate["total"], used["reports"]),
                "margin": cost.margin(plan["price_usd"], estimate["total"]),
            }
        )
    return rows


def totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    keys = (
        "reports",
        "sessions",
        "voice_minutes",
        "storage_mb",
        "deliveries",
        "est_cost_usd",
        "price_usd",
    )
    return {k: round(sum(r[k] or 0 for r in rows), 4) for k in keys}


# --- usage-reconcile -------------------------------------------------------------------------------------


async def reconcile(services: Services, period: str) -> dict[str, dict[str, Any]]:
    """Our voice seconds and tokens for the period, real organisations apart from the demo, to set beside the
    OpenAI usage page for the key's project. No OpenAI call is made."""
    out: dict[str, dict[str, Any]] = {}
    for org in [o async for o in all_orgs(services)]:
        period_row = (await usage.period_rows(services.mongo, OrgScope(org["_id"]), [period])).get(
            period
        )
        if period_row is None:
            continue
        used = usage.counters(period_row)
        group = out.setdefault(
            "demo" if is_demo(org, period_row) else "customers",
            {"voice_calls": 0, "voice_seconds": 0, "tokens": dict.fromkeys(usage.TOKEN_FIELDS, 0)},
        )
        group["voice_calls"] += used["voice_calls"]
        group["voice_seconds"] += used["voice_seconds"]
        for k in usage.TOKEN_FIELDS:
            group["tokens"][k] += used["voice_tokens"][k]
    return out


# --- plans -------------------------------------------------------------------------------------------------


async def _change_org(
    services: Services, org_id: str, changes: dict[str, Any], action: str, meta: dict[str, Any]
) -> bool:
    now = services.clock.now()

    async def body(tx: Tx) -> bool:
        orgs = tx.system("operator_orgs").coll("orgs")
        res = await orgs.update_one({"_id": org_id}, {"$set": {**changes, "updated_at": now}})
        if not res.matched:
            return False
        await audit.record(tx, OrgScope(org_id), action=action, at=now, meta=meta, **_OPERATOR)
        return True

    return await services.mongo.transaction(body)


async def set_plan(services: Services, org_id: str, plan_id: str) -> bool:
    """False: no such organisation. Raises ValueError for an unknown plan."""
    if await plans.find_plan(services, plan_id) is None:
        raise ValueError(f"no plan {plan_id!r}: one of {', '.join(plans.SEEDED)}")
    return await _change_org(
        services, org_id, {"plan_id": plan_id}, "org.plan_changed", {"plan": plan_id}
    )


async def set_override(services: Services, org_id: str, key: str, raw: str) -> bool:
    """`key=value` on the org's plan; `value` `reset` removes the override. Raises ValueError for a bad one."""
    if raw == "reset":
        if key not in plans.OVERRIDABLE:
            raise ValueError(f"{key} is not a plan entitlement")
        org = await services.mongo.system("operator_orgs").coll("orgs").find_one({"_id": org_id})
        if org is None:
            return False
        kept = {k: v for k, v in (org.get("plan_overrides") or {}).items() if k != key}
        return await _change_org(
            services,
            org_id,
            {"plan_overrides": kept},
            "org.plan_overridden",
            {"key": key, "reset": True},
        )
    value = plans.parse_override(key, raw)
    return await _change_org(
        services,
        org_id,
        {f"plan_overrides.{key}": value},
        "org.plan_overridden",
        {"key": key, "value": value},
    )


# --- usage-adjust ---------------------------------------------------------------------------------------


async def adjust(
    services: Services, org_id: str, period: str, meter: str, delta: int, reason: str
) -> bool:
    """A correction: a new `adjustment` event (events are never changed), mirrored to the org's audit log."""
    if meter not in usage.COUNTERS:
        raise ValueError(f"meter must be one of {', '.join(usage.COUNTERS)}")
    if not usage.is_period(period):
        raise ValueError("period must be YYYY-MM")
    if not reason.strip():
        raise ValueError("a reason is required")
    if await services.mongo.system("operator_orgs").coll("orgs").find_one({"_id": org_id}) is None:
        return False
    now = services.clock.now()
    scope = OrgScope(org_id)
    meta = {"meter": meter, "reason": reason.strip()[:300], "actor": "cli"}

    async def body(tx: Tx) -> bool:
        await usage.record_in(
            tx, scope, "adjustment", new_id("evt"), at=now, quantity=delta, meta=meta, period=period
        )
        await audit.record(
            tx,
            scope,
            action="usage.adjusted",
            at=now,
            meta={**meta, "period": period, "delta": delta},
            **_OPERATOR,
        )
        return True

    return await services.mongo.transaction(body)


# --- usage-backfill --------------------------------------------------------------------------------------


async def _derive(
    services: Services, scope: ProjectScope, row: Mapping[str, Any], counts: dict[str, int]
) -> None:
    """The events a session row shows happened, marked `derived`. Each is skipped if already recorded."""
    sid, demo = row["_id"], row.get("demo") is True
    meta = {"derived": True}
    started: datetime = row["started_at"]
    ended: datetime | None = row.get("ended_at")
    called = (row.get("realtime_calls") or 0) >= 1
    facts: list[tuple[str, datetime, float, dict[str, Any]]] = [
        ("session.started", started, 1, meta)
    ]
    if called:
        facts.append(("voice.connected", started, 1, meta))
    if row.get("status") == "ended" and ended is not None:
        if called:
            ceiling = (row["deadline_at"] - started).total_seconds() + 15
            facts.append(
                ("voice.seconds", ended, usage.voice_seconds(started, ended, ceiling), meta)
            )
            if row.get("ticket_skip_reason") != "empty":
                facts.append(("report.completed", ended, 1, meta))
        if tokens := usage.voice_tokens(row.get("usage")):
            facts.append(("voice.tokens", ended, sum(tokens.values()), {**meta, "tokens": tokens}))
    stored = int(row.get("media_bytes") or 0) + int(row.get("event_bytes") or 0)
    if stored and row.get("status") != "active":
        facts.append(("storage.bytes", ended or row["deadline_at"], stored, meta))
    for kind, at, quantity, event_meta in facts:
        if await usage.record(
            services.mongo, scope, kind, sid, at=at, quantity=quantity, meta=event_meta, demo=demo
        ):
            counts[kind] = counts.get(kind, 0) + 1


async def backfill(services: Services, since: datetime, only: str | None = None) -> dict[str, int]:
    """Events for every session started since `since`, and every delivery done since then. Safe to run again."""
    counts: dict[str, int] = {}
    fields = {
        k: 1
        for k in (
            "project_id",
            "status",
            "started_at",
            "ended_at",
            "deadline_at",
            "realtime_calls",
            "media_bytes",
            "event_bytes",
            "usage",
            "ticket_skip_reason",
            "demo",
        )
    }
    async for org in all_orgs(services, only):
        views = services.mongo.org(OrgScope(org["_id"]))
        for coll, query, sort in (
            ("sessions", {"started_at": {"$gte": since}}, "started_at"),
            ("deliveries", {"status": "succeeded", "done_at": {"$gte": since}}, "done_at"),
        ):
            skip = 0
            while True:
                rows = await views.coll(coll).find(  # type: ignore[arg-type]
                    query,
                    limit=PAGE,
                    skip=skip,
                    sort=[(sort, 1), ("_id", 1)],
                    projection=fields if coll == "sessions" else {"project_id": 1, "done_at": 1},
                )
                for row in rows:
                    scope = ProjectScope(org["_id"], row["project_id"])
                    if coll == "sessions":
                        await _derive(services, scope, row, counts)
                    elif await usage.record(
                        services.mongo,
                        scope,
                        "delivery.created",
                        row["_id"],
                        at=row["done_at"],
                        meta={"derived": True},
                    ):
                        counts["delivery.created"] = counts.get("delivery.created", 0) + 1
                if len(rows) < PAGE:
                    break
                skip += PAGE
    return counts
