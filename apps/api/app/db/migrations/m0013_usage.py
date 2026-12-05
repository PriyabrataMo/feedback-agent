"""
0013: usage tracking and plans (docs/usage.md).

- `usage_events`: one row per billable or costly fact (a session started, a voice call connected, its seconds, a
  completed report, a summary, the bytes stored, a delivery, the voice tokens, an operator's adjustment). The `_id`
  is `<kind>:<the fact's id>`, so writing one twice is refused by the key: a retried `/end`, a second worker or the
  reaper racing `/end` cannot count it twice. The data layer never updates or deletes one (append-only).
- `usage_periods`: one row per org and period, `_id` `<org>:<YYYY-MM>`, the sum of that period's events, kept in
  the same transaction as each event so the Usage page reads one document.
- `plans`: the plan catalog, seeded here. An operator's edit to a row survives a re-run: only missing rows are made.
- `orgs.plan_id`: every org that existed gets the Pilot plan written on it. An org without one reads as the default.

Expand only: three collections the running build never names, and a field on `orgs` its validator already allows.
"""

import logging
from typing import Any, Final

from ..ddl import Backfill, CreateCollection, CreateIndex
from ..migrate import Migration
from ..scoped import Database
from .m0001_init import BOOL, DATE, ID, OBJECT, one_of, text, validator

log = logging.getLogger("app.db.migrations")

# An org with no `plan_id` reads as this. Pilot while there is no self-serve sign-up; migration 0013 also writes
# it on every org that existed, so changing this default later moves only orgs made after the change.
DEFAULT_PLAN: Final = "pilot"

FEATURES: Final = (
    "integrations",
    "replay",
    "console",
    "network",
    "masking",
    "insights",
    "triage",
    "audit_log",
    "api_tokens",
    "cli",
    "mcp",
)
# The owner's retention picker (config.RETENTION_CHOICES), frozen here with the rest of the seed.
_ALL_RETENTION: Final = [10, 15, 30, 45, 60, 90]

# Prices in USD a month, billed monthly. Phase 1 uses them only for the operator's margin column.
SEED: Final[tuple[dict[str, Any], ...]] = (
    {
        "_id": "free",
        "name": "Free",
        "price_usd": 0,
        "reports_per_period": 20,
        "max_report_seconds": 180,
        "projects": 1,
        "seats": 3,
        "retention_days_choices": [10, 15, 30],
        "org_daily_sessions": 20,
        "features": list(FEATURES),
    },
    {
        # Design partners: Business features, capped at 100 reports a month, free.
        "_id": "pilot",
        "name": "Pilot",
        "price_usd": 0,
        "reports_per_period": 100,
        "max_report_seconds": 600,
        "projects": 10,
        "seats": None,
        "retention_days_choices": _ALL_RETENTION,
        "org_daily_sessions": 300,
        "features": list(FEATURES),
    },
    {
        "_id": "team",
        "name": "Team",
        "price_usd": 59,
        "reports_per_period": 150,
        "max_report_seconds": 300,
        "projects": 3,
        "seats": None,
        "retention_days_choices": _ALL_RETENTION,
        "org_daily_sessions": 100,
        "features": list(FEATURES),
    },
    {
        "_id": "business",
        "name": "Business",
        "price_usd": 249,
        "reports_per_period": 750,
        "max_report_seconds": 600,
        "projects": 10,
        "seats": None,
        "retention_days_choices": _ALL_RETENTION,
        "org_daily_sessions": 300,
        "features": list(FEATURES),
    },
    {
        "_id": "enterprise",
        "name": "Enterprise",
        "price_usd": 1000,
        "reports_per_period": 2500,
        "max_report_seconds": 600,
        "projects": 50,
        "seats": None,
        "retention_days_choices": _ALL_RETENTION,
        "org_daily_sessions": None,
        "features": list(FEATURES),
    },
)

PERIOD = {"bsonType": "string", "pattern": r"^[0-9]{4}-[0-9]{2}$"}
NUMBER = {"bsonType": ["int", "long", "double"]}
EVENT_KINDS = (
    "session.started",
    "voice.connected",
    "voice.seconds",
    "report.completed",
    "ai.summary",
    "storage.bytes",
    "delivery.created",
    "voice.tokens",
    "adjustment",
)


async def _seed_plans(db: Database) -> None:
    for plan in SEED:
        await db["plans"].update_one({"_id": plan["_id"]}, {"$setOnInsert": plan}, upsert=True)


async def _pin_plans(db: Database) -> None:
    res = await db["orgs"].update_many(
        {"plan_id": {"$exists": False}}, {"$set": {"plan_id": DEFAULT_PLAN}}
    )
    log.info("0013: %s organisations given the %s plan", res.modified_count, DEFAULT_PLAN)


STEPS = (
    CreateCollection(
        "usage_events",
        validator(
            ["org_id", "kind", "quantity", "occurred_at", "period"],
            {
                "_id": text(max_len=200, pattern=r"^[a-z.]+:[A-Za-z0-9_-]+$"),
                "org_id": ID,
                "project_id": ID,
                "kind": one_of(*EVENT_KINDS),
                "quantity": NUMBER,
                "occurred_at": DATE,
                "period": PERIOD,
                "demo": BOOL,
                "meta": OBJECT,
            },
        ),
    ),
    CreateIndex("usage_events", "org_period", (("org_id", 1), ("period", 1), ("kind", 1))),
    CreateCollection(
        "usage_periods",
        validator(
            ["org_id", "period"],
            {
                "_id": text(max_len=100, pattern=r"^[A-Za-z0-9_-]+:[0-9]{4}-[0-9]{2}$"),
                "org_id": ID,
                "period": PERIOD,
                "period_start": DATE,
                "period_end": DATE,
                "demo": BOOL,
                "updated_at": DATE,
            },
        ),
    ),
    CreateIndex("usage_periods", "period_org", (("period", 1), ("org_id", 1))),
    CreateCollection(
        "plans",
        validator(
            ["name", "features"],
            {
                "_id": text(max_len=40, pattern=r"^[a-z][a-z0-9_-]*$"),
                "name": text(max_len=60),
                "features": {"bsonType": "array"},
            },
        ),
    ),
    Backfill("seed_plans", _seed_plans),
    Backfill("pin_existing_orgs_to_pilot", _pin_plans),
)

MIGRATION = Migration("0013", "usage", STEPS)
