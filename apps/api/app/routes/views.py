"""
Saved views: named filters over the sessions list, one person's or the whole organisation's. Logic and the rules
about who may change one: app/tenancy/views.py.
"""

from typing import Any

from fastapi import APIRouter, Depends

from .. import api_docs as docs
from ..api_models import CreateViewBody, SavedView, SavedViews, UpdateViewBody
from ..state import ServicesDep
from ..tenancy import views
from .deps import ActorDep, Body, IdemDep, SessionsRead, SessionsWrite, no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}/views", dependencies=[Depends(no_store)])


@router.get(
    "",
    **docs.op(
        "listSavedViews",
        "List saved views",
        tag=docs.VIEWS,
        ok=SavedViews,
        description="The caller's own views and every view shared with the organisation. A view is a name for a "
        "filter of the sessions list: pass its `filter` to `listSessions` to get what it shows (`assignee: me` "
        "means the caller).",
    ),
)
async def list_views(
    access: SessionsRead, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return {"views": await views.list_views(services, actor, access)}


@router.post(
    "",
    **docs.op(
        "createSavedView",
        "Save a view",
        tag=docs.VIEWS,
        status=201,
        ok=SavedView,
        body=CreateViewBody,
        description="Names a filter of the sessions list. It is the caller's own unless `shared` is true, which "
        "shows it to everyone in the organisation. Up to 30 personal views per person and 30 shared ones per "
        "organisation.",
    ),
)
async def create_view(
    body: Body, access: SessionsWrite, actor: ActorDep, services: ServicesDep, idem: IdemDep
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: views.create(
            services, actor, access, body.get("name"), body.get("filter"), body.get("shared")
        ),
    )


@router.patch(
    "/{view_id}",
    **docs.op(
        "updateSavedView",
        "Change a saved view",
        tag=docs.VIEWS,
        ok=SavedView,
        body=UpdateViewBody,
        description="Rename it, replace its filter, or share it or take it back. Only the owner changes a view. "
        "An admin may also take someone else's shared view off the shared list with `shared: false`. Someone "
        "else's personal view is `404`.",
    ),
)
async def update_view(
    view_id: str, body: Body, access: SessionsWrite, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await views.update(services, actor, access, view_id, body)


@router.delete(
    "/{view_id}",
    **docs.op(
        "deleteSavedView",
        "Delete a saved view",
        tag=docs.VIEWS,
        status=204,
        description="The owner may delete their own view; an admin may also delete one that is shared. "
        "Deleting a view never touches the sessions it showed.",
    ),
)
async def delete_view(
    view_id: str, access: SessionsWrite, actor: ActorDep, services: ServicesDep
) -> None:
    await views.delete(services, actor, access, view_id)
