"""
An organisation's recorded sessions, for its members.

Sessions still live in the data plane's own store, keyed by project. A member sees a session only when
its project is one of their organisation's, so every route starts from the organisation's project ids
and a session of any other project is a 404, the same as one that does not exist.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from ..sessions import Session
from ..state import ServicesDep
from ..tenancy import projects as projects_logic
from ..tenancy.errors import Invalid, NotFound
from .admin import detail_of, events_of, media_of
from .dashboard import Viewer, _no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}/sessions", dependencies=[Depends(_no_store)])

MAX_LISTED = 200


async def _project_ids(services: ServicesDep, access: Viewer) -> list[str]:
    return [project["id"] for project in await projects_logic.list_projects(services, access)]


ProjectIds = Annotated[list[str], Depends(_project_ids)]


def _owned(request: Request, session_id: str, project_ids: list[str]) -> Session:
    session = request.app.state.store.get(session_id)
    if session is None or session.project_id not in project_ids:
        raise NotFound()
    return session


@router.get("")
async def list_sessions(
    request: Request, access: Viewer, project_ids: ProjectIds, project: str | None = None
) -> dict[str, Any]:
    if project is not None:
        if project not in project_ids:
            raise Invalid("invalid_project")
        project_ids = [project]
    sessions = request.app.state.store.list_for_projects(project_ids, limit=MAX_LISTED)
    return {"sessions": [session.to_api() for session in sessions]}


@router.get("/{session_id}")
async def session_detail(
    session_id: str, request: Request, access: Viewer, project_ids: ProjectIds
) -> dict[str, Any]:
    return await detail_of(request, _owned(request, session_id, project_ids))


@router.get("/{session_id}/events")
async def session_events(
    session_id: str, request: Request, access: Viewer, project_ids: ProjectIds
) -> list[dict[str, Any]]:
    return await events_of(request, _owned(request, session_id, project_ids))


@router.get("/{session_id}/media")
async def session_media(
    session_id: str, request: Request, access: Viewer, project_ids: ProjectIds
) -> Response:
    return await media_of(request, _owned(request, session_id, project_ids))
