"""
Plans as data (.audit billing-plan §5.3): what each plan includes. The catalog is the `plans` collection, seeded
by migration 0013 from its `SEED`; an organisation names its plan in `orgs.plan_id` and an operator may change
any entitlement for one organisation in `orgs.plan_overrides` (`python -m app.cli plan-set` / `plan-override`).

Phase 1 enforces nothing: the plan is shown on the Usage page and in the operator's report, and the 80% and 100%
lines are warnings. `None` for a number means "no plan limit" (the platform's own ceilings still apply).
"""

from collections.abc import Mapping
from typing import Any, Final

from ..db.migrations.m0013_usage import DEFAULT_PLAN, FEATURES, SEED
from ..state import Services

SEEDED: Final = {p["_id"]: p for p in SEED}

# What an override may change, and what each must be. A number may be None ("no plan limit").
_NUMBERS: Final = (
    "price_usd",
    "reports_per_period",
    "max_report_seconds",
    "projects",
    "seats",
    "org_daily_sessions",
)
_LISTS: Final = ("retention_days_choices", "features")
OVERRIDABLE: Final = (*_NUMBERS, *_LISTS)


def parse_override(key: str, raw: str) -> Any:
    """An operator's `key=value` as the value to store. Raises ValueError for an unknown key or a bad value."""
    if key not in OVERRIDABLE:
        raise ValueError(f"{key} is not a plan entitlement: one of {', '.join(OVERRIDABLE)}")
    if key in _NUMBERS:
        if raw in ("none", "null", "unlimited"):
            return None
        if not raw.isdigit():
            raise ValueError(f"{key} must be a whole number or 'unlimited'")
        return int(raw)
    items = [item.strip() for item in raw.split(",") if item.strip()]
    if key == "retention_days_choices":
        if not items or not all(item.isdigit() for item in items):
            raise ValueError(
                "retention_days_choices must be days separated by commas, e.g. 10,30,90"
            )
        return sorted({int(item) for item in items})
    unknown = sorted(set(items) - set(FEATURES))
    if unknown:
        raise ValueError(f"unknown features: {', '.join(unknown)}")
    return items


def _valid(key: str, value: Any) -> bool:
    if key in _NUMBERS:
        return value is None or (
            isinstance(value, int) and not isinstance(value, bool) and value >= 0
        )
    return isinstance(value, list)


def plan_id_of(org: Mapping[str, Any]) -> str:
    chosen = org.get("plan_id")
    return chosen if isinstance(chosen, str) and chosen else DEFAULT_PLAN


async def find_plan(services: Services, plan_id: str) -> dict[str, Any] | None:
    """The catalog's row, or the seed's while migration 0013 has not run. None: no such plan."""
    row = await services.mongo.identity().coll("plans").find_one({"_id": plan_id})
    return row or SEEDED.get(plan_id)


def effective(plan: Mapping[str, Any], org: Mapping[str, Any]) -> dict[str, Any]:
    """The plan with the org's overrides applied; `overridden` names what an operator changed."""
    out = {key: plan.get(key) for key in ("_id", "name", *OVERRIDABLE)}
    raw = org.get("plan_overrides")
    overridden = []
    if isinstance(raw, Mapping):
        for key in OVERRIDABLE:
            if key in raw and _valid(key, raw[key]):
                out[key] = raw[key]
                overridden.append(key)
    out["overridden"] = overridden
    return out


async def plan_for(services: Services, org: Mapping[str, Any]) -> dict[str, Any]:
    """The org's effective plan. An unknown `plan_id` (a typo by hand) reads as the default plan."""
    plan = await find_plan(services, plan_id_of(org)) or SEEDED[DEFAULT_PLAN]
    return effective(plan, org)
