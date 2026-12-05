"""
Usage: what an organisation used, as events the server writes from facts it owns (docs/usage.md).

Every event has a deterministic `_id`, `<kind>:<the fact's id>` (`report.completed:ses_…`), and is written at most
once: `record_in` looks for it, inserts it and adds it to the period's rollup (`usage_periods`) in one transaction,
so a retried `/end`, two workers or the reaper racing `/end` count a fact once, and the rollup is always the sum of
its events. Nothing here refuses anything: phase 1 shows usage, it does not limit it.

A period is a calendar month in UTC (`YYYY-MM`), stored on each event and rollup with its start and end, so a
billing anchor can replace the calendar later without touching what was recorded.
"""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from ..db import DuplicateKey, Mongo, Tx
from ..state import Services
from . import lifecycle, plans
from .scope import OrgScope, ProjectScope

log = logging.getLogger("showbug.usage")

# The rollup's counters. `by_project.<id>.<counter>` holds the same per project for the PROJECT_COUNTERS.
COUNTERS: Final = (
    "sessions",
    "voice_calls",
    "voice_seconds",
    "reports",
    "ai_summaries",
    "ai_prompt_tokens",
    "ai_completion_tokens",
    "storage_bytes",
    "deliveries",
)
PROJECT_COUNTERS: Final = ("sessions", "voice_seconds", "reports", "storage_bytes", "deliveries")
# The realtime model's tokens by modality, summed from the SDK's `usage` (cost estimates only, never billed).
TOKEN_FIELDS: Final = (
    "audio_in",
    "audio_in_cached",
    "text_in",
    "text_in_cached",
    "image_in",
    "image_in_cached",
    "audio_out",
    "text_out",
)
_SIMPLE: Final = {
    "session.started": "sessions",
    "voice.connected": "voice_calls",
    "voice.seconds": "voice_seconds",
    "report.completed": "reports",
    "storage.bytes": "storage_bytes",
    "delivery.created": "deliveries",
}
# A page reports its own token counts, so one session's are capped: a tampered page cannot inflate a cost by much.
MAX_SESSION_TOKENS: Final = 5_000_000
TREND_PERIODS: Final = 6


# --- periods -----------------------------------------------------------------------------------------


def period_of(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m")


def period_bounds(period: str) -> tuple[datetime, datetime]:
    """The period's first instant and the first instant after it."""
    start = datetime.strptime(period, "%Y-%m").replace(tzinfo=UTC)
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end


def previous_periods(period: str, n: int) -> list[str]:
    """The `n` periods ending with this one, oldest first."""
    out = [period]
    start, _ = period_bounds(period)
    for _ in range(n - 1):
        start = (start - timedelta(days=1)).replace(day=1)
        out.append(period_of(start))
    return list(reversed(out))


def is_period(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 7:
        return False
    try:
        start, _ = period_bounds(value)
    except ValueError:
        return False
    return 2000 <= start.year <= 2999


# --- what an event adds ---------------------------------------------------------------------------------


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return 0
    return max(0, min(int(value), MAX_SESSION_TOKENS))


def voice_tokens(usage: Mapping[str, Any] | None) -> dict[str, int]:
    """The SDK's summed `response.done` usage (cleaned by routes/sdk.py) as tokens by modality."""
    if not isinstance(usage, Mapping):
        return {}
    inp = usage.get("input_token_details")
    inp = inp if isinstance(inp, Mapping) else {}
    cached = inp.get("cached_tokens_details")
    cached = cached if isinstance(cached, Mapping) else {}
    out = usage.get("output_token_details")
    out = out if isinstance(out, Mapping) else {}
    audio_c, text_c, image_c = (
        _int(cached.get(k)) for k in ("audio_tokens", "text_tokens", "image_tokens")
    )
    tokens = {
        "audio_in": max(0, _int(inp.get("audio_tokens")) - audio_c),
        "audio_in_cached": audio_c,
        "text_in": max(0, _int(inp.get("text_tokens")) - text_c),
        "text_in_cached": text_c,
        "image_in": max(0, _int(inp.get("image_tokens")) - image_c),
        "image_in_cached": image_c,
        "audio_out": _int(out.get("audio_tokens")),
        "text_out": _int(out.get("text_tokens")),
    }
    return {k: v for k, v in tokens.items() if v}


def increments(kind: str, quantity: float, meta: Mapping[str, Any]) -> dict[str, float]:
    """The rollup counters an event adds to."""
    if kind in _SIMPLE:
        return {_SIMPLE[kind]: quantity}
    if kind == "ai.summary":
        return {
            "ai_summaries": quantity,
            "ai_prompt_tokens": _int(meta.get("prompt_tokens")),
            "ai_completion_tokens": _int(meta.get("completion_tokens")),
        }
    if kind == "voice.tokens":
        tokens = meta.get("tokens")
        tokens = tokens if isinstance(tokens, Mapping) else {}
        return {f"voice_tokens.{k}": _int(tokens.get(k)) for k in TOKEN_FIELDS if tokens.get(k)}
    if kind == "adjustment":
        meter = meta.get("meter")
        return {str(meter): quantity} if meter in COUNTERS else {}
    raise ValueError(f"unknown usage event kind {kind!r}")


# --- recording --------------------------------------------------------------------------------------------


async def record_in(
    tx: Tx | Mongo,
    scope: ProjectScope | OrgScope,
    kind: str,
    key: str,
    *,
    at: datetime,
    quantity: float = 1,
    meta: Mapping[str, Any] | None = None,
    demo: bool = False,
    period: str | None = None,
) -> bool:
    """
    Writes one event and adds it to its period, unless it was written before. Call it inside the transaction of the
    fact it records; `record` makes one for a fact that has none. True: this call wrote it.
    """
    event_id = f"{kind}:{key}"
    org = OrgScope(scope.org_id)
    events = tx.org(org).coll("usage_events")
    if await events.find_one({"_id": event_id}, projection={"_id": 1}):
        return False
    period = period or period_of(at)
    doc: dict[str, Any] = {
        "_id": event_id,
        "kind": kind,
        "quantity": quantity,
        "occurred_at": at,
        "period": period,
    }
    if meta:
        doc["meta"] = dict(meta)
    if demo:
        doc["demo"] = True
    view = tx.project(scope) if isinstance(scope, ProjectScope) else tx.org(scope)
    await view.coll("usage_events").insert_one(doc)
    inc = increments(kind, quantity, meta or {})
    if isinstance(scope, ProjectScope):
        inc |= {
            f"by_project.{scope.project_id}.{name}": n
            for name, n in list(inc.items())
            if name in PROJECT_COUNTERS
        }
    start, end = period_bounds(period)
    update: dict[str, Any] = {
        "$setOnInsert": {"period": period, "period_start": start, "period_end": end},
        "$set": {"updated_at": at, **({"demo": True} if demo else {})},
    }
    if inc := {k: v for k, v in inc.items() if v}:
        update["$inc"] = inc
    await (
        tx.org(org)
        .coll("usage_periods")
        .update_one({"_id": f"{scope.org_id}:{period}"}, update, upsert=True)
    )
    return True


async def record(
    mongo: Mongo,
    scope: ProjectScope | OrgScope,
    kind: str,
    key: str,
    *,
    at: datetime,
    quantity: float = 1,
    meta: Mapping[str, Any] | None = None,
    demo: bool = False,
    period: str | None = None,
) -> bool:
    """`record_in` in a transaction of its own. A writer that lost a race to the same event gets False."""

    async def body(tx: Tx) -> bool:
        return await record_in(
            tx, scope, kind, key, at=at, quantity=quantity, meta=meta, demo=demo, period=period
        )

    try:
        return await mongo.transaction(body)
    except DuplicateKey:
        return False


async def record_quietly(mongo: Mongo, scope: ProjectScope, kind: str, key: str, **kw: Any) -> None:
    """For a fact outside a transaction (a session started, a call connected or hung up): a failure to count it is
    logged, never the request's failure."""
    try:
        await record(mongo, scope, kind, key, **kw)
    except Exception:
        log.exception("could not record usage %s:%s", kind, key)


def voice_seconds(connected_at: datetime, hung_up_at: datetime, ceiling: float) -> int:
    """Seconds a call was open, clamped to [0, the session's cap plus the hang-up grace]."""
    return int(max(0.0, min((hung_up_at - connected_at).total_seconds(), ceiling)))


async def session_ended(
    tx: Tx, scope: ProjectScope, row: Mapping[str, Any], *, at: datetime, empty: bool, usage: Any
) -> None:
    """In `/end`'s transaction, from the session row as it was: the completed report (the billed unit: not empty and
    its voice call connected), the bytes it stored and the voice tokens its page reported."""
    sid, demo = row["_id"], row.get("demo") is True
    if not empty and (row.get("realtime_calls") or 0) >= 1:
        await record_in(tx, scope, "report.completed", sid, at=at, demo=demo)
    await storage_used(tx, scope, row, at=at)
    if tokens := voice_tokens(usage):
        await record_in(
            tx,
            scope,
            "voice.tokens",
            sid,
            at=at,
            quantity=sum(tokens.values()),
            meta={"tokens": tokens},
            demo=demo,
        )


async def storage_used(
    tx: Tx | Mongo, scope: ProjectScope, row: Mapping[str, Any], *, at: datetime, **meta: Any
) -> None:
    stored = int(row.get("media_bytes") or 0) + int(row.get("event_bytes") or 0)
    if stored > 0:
        await record_in(
            tx,
            scope,
            "storage.bytes",
            row["_id"],
            at=at,
            quantity=stored,
            meta=meta or None,
            demo=row.get("demo") is True,
        )


async def session_closed(services: Services, scope: ProjectScope, row: Mapping[str, Any]) -> None:
    """
    The finalise job, for every session that is over (ended or abandoned): the bytes it stored, and the seconds of a
    voice call no hang-up counted (the API restarted while it was open). Both are no-ops when already recorded.
    """
    now = services.clock.now()
    await storage_used(services.mongo, scope, row, at=now)
    if (row.get("realtime_calls") or 0) < 1:
        return
    org = services.mongo.org(OrgScope(scope.org_id)).coll("usage_events")
    if await org.find_one({"_id": f"voice.seconds:{row['_id']}"}, projection={"_id": 1}):
        return
    connected = await org.find_one({"_id": f"voice.connected:{row['_id']}"})
    started: datetime = connected["occurred_at"] if connected else row["started_at"]
    deadline: datetime = row["deadline_at"]
    ceiling = (deadline - row["started_at"]).total_seconds() + 15
    ended: datetime = row.get("ended_at") or deadline
    await record(
        services.mongo,
        scope,
        "voice.seconds",
        row["_id"],
        at=ended,
        quantity=voice_seconds(started, ended, ceiling),
        meta={"derived": "finalize"},
        demo=row.get("demo") is True,
    )


# --- reading ----------------------------------------------------------------------------------------------


def counters(row: Mapping[str, Any] | None) -> dict[str, Any]:
    """A rollup's counters, zero where nothing was recorded."""
    row = row or {}
    tokens = row.get("voice_tokens")
    tokens = tokens if isinstance(tokens, Mapping) else {}
    return {
        **{name: row.get(name) or 0 for name in COUNTERS},
        "voice_tokens": {k: tokens.get(k) or 0 for k in TOKEN_FIELDS},
    }


async def period_rows(
    mongo: Mongo, scope: OrgScope, periods: list[str]
) -> dict[str, dict[str, Any]]:
    rows = await (
        mongo.org(scope)
        .coll("usage_periods")
        .find({"_id": {"$in": [f"{scope.org_id}:{p}" for p in periods]}}, limit=len(periods))
    )
    return {row["period"]: row for row in rows}


def threshold(used: int, included: int | None) -> tuple[int | None, str]:
    """Percent of the included reports used, and the banner level: ok, warning (80%) or reached (100%)."""
    if not included:
        return None, "ok"
    percent = int(used * 100 / included)
    return percent, "reached" if percent >= 100 else "warning" if percent >= 80 else "ok"


def _project_rows(row: Mapping[str, Any] | None, names: Mapping[str, str]) -> list[dict[str, Any]]:
    by_project = (row or {}).get("by_project") or {}
    ids = sorted(set(by_project) | set(names), key=lambda pid: (names.get(pid) or "~", pid))
    out = []
    for pid in ids:
        got = by_project.get(pid) or {}
        out.append(
            {
                "projectId": pid,
                "name": names.get(pid),
                "reports": got.get("reports") or 0,
                "sessions": got.get("sessions") or 0,
                "voiceSeconds": got.get("voice_seconds") or 0,
                "storageBytes": got.get("storage_bytes") or 0,
                "deliveries": got.get("deliveries") or 0,
            }
        )
    return out


async def org_usage(
    services: Services, scope: OrgScope, org: Mapping[str, Any], period: str | None
) -> dict[str, Any]:
    """What the Usage page and `GET /orgs/{org}/usage` show: the plan, this period's meters, each project, the trend."""
    current = period_of(services.clock.now())
    period = period or current
    plan = await plans.plan_for(services, org)
    trend_periods = previous_periods(period, TREND_PERIODS)
    rows = await period_rows(services.mongo, scope, trend_periods)
    row = rows.get(period)
    used = counters(row)
    views = services.mongo.org(scope)
    projects = await views.coll("projects").find(
        {"status": {"$in": ["active", "suspended"]}}, limit=200, projection={"_id": 1, "name": 1}
    )
    names = {p["_id"]: p.get("name") or p["_id"] for p in projects}
    seats = await views.coll("memberships").count({})
    percent, level = threshold(used["reports"], plan["reports_per_period"])
    choices = plan["retention_days_choices"] or []
    start, end = period_bounds(period)
    return {
        "period": period,
        "current": period == current,
        "periodStart": start,
        "periodEnd": end,
        "plan": {
            "id": plan["_id"],
            "name": plan["name"],
            "reportsPerPeriod": plan["reports_per_period"],
            "maxReportSeconds": plan["max_report_seconds"],
            "projects": plan["projects"],
            "seats": plan["seats"],
            "retentionDaysChoices": choices,
            "orgDailySessions": plan["org_daily_sessions"],
            "features": plan["features"] or [],
            "overridden": plan["overridden"],
        },
        "meters": {
            "reports": {"used": used["reports"], "included": plan["reports_per_period"]},
            "sessions": used["sessions"],
            "voiceCalls": used["voice_calls"],
            "voiceSeconds": used["voice_seconds"],
            "storageBytes": used["storage_bytes"],
            "deliveries": used["deliveries"],
            "aiSummaries": used["ai_summaries"],
            "projects": {"used": len(names), "allowed": plan["projects"]},
            "seats": {"used": seats, "allowed": plan["seats"]},
            "retention": {
                "days": lifecycle.retention_days(org),
                "max": max(choices) if choices else None,
            },
        },
        "percent": percent,
        "level": level if period == current else "ok",
        "byProject": _project_rows(row, names),
        "trend": [
            {
                "period": p,
                "reports": (rows.get(p) or {}).get("reports") or 0,
                "sessions": (rows.get(p) or {}).get("sessions") or 0,
                "voiceSeconds": (rows.get(p) or {}).get("voice_seconds") or 0,
            }
            for p in trend_periods
        ],
    }
