"""
The trends of an organisation's Insights page: a few aggregations over the org's own sessions (the scoped view puts
the org first), counted from ended sessions started in the range; days are UTC. Nothing is stored that could drift:
every number is recomputed from the reports when it is read.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import ScopedCollection
from ..tenancy.recordings import iso
from ..tenancy.triage import triage_filter

SEVERITIES: Final = ("critical", "high", "medium", "low")
TOP: Final = 8
UNTRIAGED_CAP: Final = 1000
_SEVERITY = "$ticket_draft.severity"


def _ended(since: datetime, project_ids: list[str]) -> dict[str, Any]:
    return {"project_id": {"$in": project_ids}, "status": "ended", "started_at": {"$gte": since}}


async def _top(sessions: ScopedCollection, match: Mapping[str, Any], field: str) -> list[dict]:
    return await sessions.aggregate(
        [
            {"$match": {**match, field: {"$type": "string"}}},
            {"$group": {"_id": f"${field}", "n": {"$sum": 1}}},
            {"$sort": {"n": -1, "_id": 1}},
            {"$limit": TOP},
        ]
    )


def _day(when: datetime) -> datetime:
    return when.replace(hour=0, minute=0, second=0, microsecond=0)


def _dates(since: datetime, days: int) -> list[str]:
    return [(since + timedelta(days=n)).strftime("%Y-%m-%d") for n in range(days)]


async def _per_day(sessions: ScopedCollection, match: Mapping[str, Any]) -> dict[str, dict]:
    """date -> severity (or "unknown") -> reports."""
    rows = await sessions.aggregate(
        [
            {"$match": dict(match)},
            {
                "$group": {
                    "_id": {
                        "d": {"$dateToString": {"format": "%Y-%m-%d", "date": "$started_at"}},
                        "s": {"$ifNull": [_SEVERITY, "unknown"]},
                    },
                    "n": {"$sum": 1},
                }
            },
        ]
    )
    days: dict[str, dict] = {}
    for row in rows:
        severity = row["_id"]["s"] if row["_id"]["s"] in SEVERITIES else "unknown"
        bucket = days.setdefault(row["_id"]["d"], {})
        bucket[severity] = bucket.get(severity, 0) + row["n"]
    return days


async def stats(
    sessions: ScopedCollection,
    project_ids: list[str],
    *,
    now: datetime,
    days: int,
) -> dict[str, Any]:
    """Reports per day by severity, the pages and failing requests seen most, and the untriaged backlog."""
    since = _day(now) - timedelta(days=days - 1)
    match = _ended(since, project_ids)
    daily = await _per_day(sessions, match)
    people = await sessions.aggregate(
        [
            {"$match": {**match, "end_user.userId": {"$type": "string"}}},
            {"$group": {"_id": "$end_user.userId"}},
            {"$count": "n"},
        ]
    )
    pages = await _top(sessions, match, "env.page")
    requests = await _top(sessions, match, "sig.request")
    # The whole backlog, of any date: ended and still `new`, which a row with no `triage` field also is.
    untriaged = await sessions.count(
        {
            "project_id": {"$in": project_ids},
            "status": "ended",
            "triage": triage_filter("new"),
        },
        limit=UNTRIAGED_CAP,
    )
    rows = [
        {
            "date": date,
            "total": sum(daily.get(date, {}).values()),
            **{s: daily.get(date, {}).get(s, 0) for s in (*SEVERITIES, "unknown")},
        }
        for date in _dates(since, days)
    ]
    return {
        "days": days,
        "from": iso(since),
        "to": iso(now),
        "totals": {
            "reports": sum(r["total"] for r in rows),
            "highSeverity": sum(r["critical"] + r["high"] for r in rows),
            "users": people[0]["n"] if people else 0,
            "untriaged": untriaged,
        },
        "daily": rows,
        "topPages": [{"page": r["_id"], "reports": r["n"]} for r in pages],
        "topRequests": [{"request": r["_id"], "reports": r["n"]} for r in requests],
    }


async def delivery_health(
    views: Any, projects: Mapping[str, str], *, since: datetime
) -> dict[str, Any]:
    """What reached the integrations since then, and the integrations that need someone (`projects`: id -> name)."""
    ids = list(projects)
    counts = await views.coll("deliveries").aggregate(
        [
            {
                "$match": {
                    "project_id": {"$in": ids},
                    "created_at": {"$gte": since},
                    "test": {"$ne": True},
                }
            },
            {"$group": {"_id": "$status", "n": {"$sum": 1}}},
        ]
    )
    by = {row["_id"]: row["n"] for row in counts}
    rows = await views.coll("destinations").find(
        {
            "project_id": {"$in": ids},
            "$or": [{"status": {"$in": ["paused", "error"]}}, {"health.failures": {"$gt": 0}}],
        },
        limit=50,
        sort=[("updated_at", -1)],
    )
    problems = [
        {
            "destinationId": row["_id"],
            "projectId": row["project_id"],
            "projectName": projects.get(row["project_id"]),
            "kind": row["kind"],
            "status": row["status"] if row["status"] in ("paused", "error") else "failing",
            "lastError": (row.get("health") or {}).get("last_error"),
            "since": iso((row.get("health") or {}).get("last_error_at") or row.get("updated_at")),
        }
        for row in rows
    ]
    return {
        "succeeded": by.get("succeeded", 0),
        "failed": by.get("dead", 0),
        "pending": by.get("pending", 0) + by.get("running", 0),
        "problems": problems,
    }
