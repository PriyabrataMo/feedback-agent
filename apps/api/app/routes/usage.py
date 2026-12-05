"""
An organisation's plan and usage (app/tenancy/usage.py, docs/usage.md): owners and admins only, as is the Usage page.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from .. import api_docs as docs
from ..api_models import Usage
from ..state import ServicesDep
from ..tenancy import usage
from ..tenancy.errors import Invalid
from .deps import UsageRead, no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}", dependencies=[Depends(no_store)])

Period = Annotated[
    str | None,
    Query(description="A calendar month in UTC, `YYYY-MM`; the current one when omitted."),
]


@router.get(
    "/usage",
    **docs.op(
        "getUsage",
        "Get the plan and usage",
        tag=docs.USAGE,
        ok=Usage,
        description="The plan, the period's meters, each project's usage and the last six periods. Informational: "
        "nothing is refused when a meter passes its plan's figure.",
    ),
)
async def get_usage(
    access: UsageRead, services: ServicesDep, period: Period = None
) -> dict[str, Any]:
    if period is not None and not usage.is_period(period):
        raise Invalid("invalid_period")
    return await usage.org_usage(services, access.scope, access.org, period)
