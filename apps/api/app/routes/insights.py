"""
The trends of an organisation's Insights page (app/insights/reads.py). The facets of its sessions are on the
sessions router (`GET /sessions/facets`), next to the list they filter.
"""

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from .. import api_docs as docs
from ..api_models import OrgStats
from ..insights import reads
from ..state import ServicesDep
from ..tenancy import projects as projects_logic
from ..tenancy.errors import Invalid
from ..tenancy.scopes import allows
from .deps import ActorDep, SessionsRead, no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}", dependencies=[Depends(no_store)])

Days = Annotated[int, Query(ge=1, le=90, description="How many days back, 1 to 90.")]
Project = Annotated[str | None, Query(description="Only this project's sessions.")]


async def project_names(
    services: ServicesDep, access: SessionsRead, project: Project = None
) -> dict[str, str]:
    """The org's projects (or the one asked for) by id, with their names."""
    found = {p["id"]: p["name"] for p in await projects_logic.list_projects(services, access)}
    if project is not None:
        if project not in found:
            raise Invalid("invalid_project")
        return {project: found[project]}
    return found


Projects = Annotated[dict[str, str], Depends(project_names)]


@router.get(
    "/stats",
    **docs.op(
        "getOrgStats",
        "Get the organisation's trends",
        tag=docs.INSIGHTS,
        ok=OrgStats,
        description="Reports per day by severity (every day of the range, UTC), the pages and failing "
        "requests reported most, the untriaged backlog and how deliveries to integrations went. Counts "
        "ended sessions started in the last `days`. `delivery` is null for a token without "
        "`integrations:read`.",
    ),
)
async def stats(
    services: ServicesDep,
    access: SessionsRead,
    actor: ActorDep,
    projects: Projects,
    days: Days = 14,
) -> dict[str, Any]:
    now = services.clock.now()
    views = services.mongo.org(access.scope)
    answer = await reads.stats(views.coll("sessions"), list(projects), now=now, days=days)
    grant = actor.api_token
    seen = grant is None or allows(grant.scopes, "integrations:read")
    answer["delivery"] = (
        await reads.delivery_health(views, projects, since=now - timedelta(days=days))
        if seen
        else None
    )
    return answer
