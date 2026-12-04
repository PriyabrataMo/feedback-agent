"""
The public demo's own routes (docs/public-demo.md), for showbugai.com/demo. Both take the demo's public key and
Origin like every widget request, and answer 404 for any project not marked `public_demo`: they can only ever speak
about the demo.
"""

from datetime import timedelta

from fastapi import APIRouter, Request

from ..http import ApiError, authenticate_sdk, jsend, read_json
from ..integrations import summary
from ..tenancy import demo
from ..tenancy.recordings import recordings_for
from ..tenancy.scope import ProjectScope

router = APIRouter(prefix="/api/v1/demo")


async def _demo(request: Request):
    auth = await authenticate_sdk(request)
    if not auth.project.public_demo or not auth.project.org_id:
        raise ApiError(404, "not_found", auth.origin)
    return auth


@router.post("/status")
async def status(request: Request):
    """Whether the demo can take another report today, so the page can offer the video before the visitor tries."""
    auth = await _demo(request)
    store = recordings_for(request.app.state, auth.project)
    started = await store.recent_count(timedelta(days=1))
    busy = started >= request.app.state.settings.demo_daily_sessions
    return jsend(
        {"busy": busy, "maxSessionSeconds": auth.project.max_session_seconds}, 200, auth.origin
    )


@router.post("/sessions/{session_id}")
async def report(session_id: str, request: Request):
    """
    The visitor's own report, redacted (`demo.public_view`), for the token their session start returned. A session of
    another project, a wrong token and no session at all are the same 404.
    """
    auth = await _demo(request)
    body = await read_json(request)
    project = auth.project
    assert project.org_id is not None
    scope = ProjectScope(project.org_id, project.id)
    services = request.app.state.services
    row = await services.mongo.project(scope).coll("sessions").find_one({"_id": session_id})
    if row is None or not demo.token_matches(row, body.get("token")):
        raise ApiError(404, "not_found", auth.origin)
    if row.get("status") != "active" and not row.get("ticket_draft"):
        # Never raises, and a burst of polls starts one.
        summary.start(request.app.state, scope, session_id)
    return jsend(demo.public_view(row), 200, auth.origin)
