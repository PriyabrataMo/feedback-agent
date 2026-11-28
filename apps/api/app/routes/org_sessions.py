"""
An organisation's recorded sessions, for its members.

A dashboard project's sessions live in MongoDB and are read through the org's scoped view, so a session
of another organisation is a 404, the same as one that does not exist.
"""

import asyncio
import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from .. import api_docs as docs
from .. import pagination
from ..api_models import SessionDetail, Sessions, TicketRetry
from ..integrations.manage import retry_session
from ..sessions import Session
from ..state import ServicesDep
from ..storage import storage_for
from ..tenancy import projects as projects_logic
from ..tenancy.errors import Invalid, NotFound
from ..tenancy.recordings import session_of
from .deps import IntegrationsWrite, SessionsPage, SessionsRead, no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}/sessions", dependencies=[Depends(no_store)])


async def _project_ids(services: ServicesDep, access: SessionsRead) -> list[str]:
    return [project["id"] for project in await projects_logic.list_projects(services, access)]


ProjectIds = Annotated[list[str], Depends(_project_ids)]


async def _owned(services: ServicesDep, access: SessionsRead, session_id: str) -> Session:
    row = await services.mongo.org(access.scope).coll("sessions").find_one({"_id": session_id})
    if row is None:
        raise NotFound()
    return session_of(row)


async def detail_of(request: Request, session: Session) -> dict:
    storage = storage_for(
        request.app.state.local_storage,
        session.project_id,
        settings=request.app.state.settings,
    )
    media, events = await asyncio.gather(
        storage.list(f"{session.prefix}/media"), storage.list(f"{session.prefix}/events")
    )
    return {**session.to_api(), "mediaChunks": len(media), "replaySegments": len(events)}


async def events_of(request: Request, session: Session) -> list[dict]:
    """The rrweb events of every stored NDJSON segment, in segment order."""
    storage = storage_for(
        request.app.state.local_storage,
        session.project_id,
        settings=request.app.state.settings,
    )
    events: list[dict] = []
    for key in await storage.list(f"{session.prefix}/events"):
        body = await storage.get_object(key)
        for line in (body or b"").decode("utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue  # a corrupt line must not break the whole replay
            if isinstance(event, dict):
                events.append(event)
    return events


async def media_of(request: Request, session: Session) -> Response:
    """One stream stitched from the session's chunks, with byte ranges so a player can seek."""
    storage = storage_for(
        request.app.state.local_storage,
        session.project_id,
        settings=request.app.state.settings,
    )
    keys = await storage.list(f"{session.prefix}/media")
    if not keys:
        raise HTTPException(404, "no media")
    parts = [await storage.get_object(k) for k in keys]
    data = b"".join(p for p in parts if p is not None)
    media_type = "video/mp4" if keys[0].endswith(".mp4") else "video/webm"
    # Byte ranges: without them <video> can't seek (transcript click-to-seek in the dashboard).
    rng = _parse_range(request.headers.get("range"), len(data))
    if rng == "invalid":
        return Response(status_code=416, headers={"Content-Range": f"bytes */{len(data)}"})
    if rng is None:
        return Response(data, media_type=media_type, headers={"Accept-Ranges": "bytes"})
    start, end = rng
    return Response(
        data[start : end + 1],
        status_code=206,
        media_type=media_type,
        headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{len(data)}"},
    )


def _parse_range(header: str | None, size: int) -> tuple[int, int] | Literal["invalid"] | None:
    """Single `bytes=a-b` / `bytes=a-` / `bytes=-n` range. None = no/ignored header, "invalid" = 416."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first, _, last = header[6:].strip().partition("-")
    try:
        if first == "":
            n = int(last)
            if n <= 0:
                return "invalid"
            start, end = max(size - n, 0), size - 1
        else:
            start = int(first)
            end = min(int(last), size - 1) if last else size - 1
    except ValueError:
        return None
    if start >= size or start > end:
        return "invalid"
    return start, end


@router.get(
    "",
    **docs.op(
        "listSessions",
        "List recorded sessions",
        tag=docs.SESSIONS,
        ok=Sessions,
        description="Newest first, across the organisation's projects or one project. Each session "
        "carries its transcript, summary, reproduction steps and ticket status.",
    ),
)
async def list_sessions(
    services: ServicesDep,
    access: SessionsRead,
    project_ids: ProjectIds,
    page: SessionsPage,
    project: Annotated[str | None, Query(description="Only this project's sessions.")] = None,
    status: Annotated[
        Literal["active", "ended", "abandoned"] | None,
        Query(description="Only sessions in this state."),
    ] = None,
) -> dict[str, Any]:
    if project is not None:
        if project not in project_ids:
            raise Invalid("invalid_project")
        project_ids = [project]
    filter_: dict[str, Any] = {"project_id": {"$in": project_ids}}
    if status is not None:
        # A cancelled session reads as abandoned (tenancy/recordings.py).
        filter_["status"] = {"$in": ["abandoned", "cancelled"]} if status == "abandoned" else status
    rows = (
        await services.mongo.org(access.scope)
        .coll("sessions")
        .find(
            {**filter_, **pagination.after_filter("started_at", page)},
            limit=page.limit + 1,
            sort=[("started_at", -1), ("_id", -1)],
        )
    )
    rows, cursor = pagination.window(rows, page, "started_at")
    return {"sessions": [session_of(row).to_api() for row in rows], "nextCursor": cursor}


@router.get(
    "/{session_id}",
    **docs.op(
        "getSession",
        "Get a session",
        tag=docs.SESSIONS,
        ok=SessionDetail,
        description="Adds how many video chunks and replay segments are stored.",
    ),
)
async def session_detail(
    session_id: str, request: Request, services: ServicesDep, access: SessionsRead
) -> dict[str, Any]:
    return await detail_of(request, await _owned(services, access, session_id))


@router.get(
    "/{session_id}/events",
    **docs.op(
        "getSessionEvents",
        "Get a session's page-replay events",
        tag=docs.SESSIONS,
        ok=list[dict[str, Any]],
        description="The rrweb events of every stored segment, in order. Large; meant for a player.",
        mcp=False,
    ),
)
async def session_events(
    session_id: str, request: Request, services: ServicesDep, access: SessionsRead
) -> list[dict[str, Any]]:
    return await events_of(request, await _owned(services, access, session_id))


@router.get(
    "/{session_id}/media",
    **docs.op(
        "getSessionMedia",
        "Download a session's screen recording",
        tag=docs.SESSIONS,
        binary="video/webm",
        mcp=False,
    ),
)
async def session_media(
    session_id: str, request: Request, services: ServicesDep, access: SessionsRead
) -> Response:
    return await media_of(request, await _owned(services, access, session_id))


@router.post(
    "/{session_id}/ticket/retry",
    **docs.op(
        "retrySessionTickets",
        "Retry a session's failed ticket deliveries",
        tag=docs.SESSIONS,
        ok=TicketRetry,
        description="Queues the session's dead deliveries again. The saved draft is reused, so nothing "
        "is re-summarised.",
    ),
)
async def retry_ticket(
    session_id: str, services: ServicesDep, access: IntegrationsWrite
) -> dict[str, Any]:
    """Queue the session's dead deliveries again. The saved draft is reused, so nothing is re-summarised."""
    session = await _owned(services, access, session_id)
    await retry_session(services, access, session)
    services.worker.wake()
    return {"ticketStatus": (await _owned(services, access, session_id)).ticket_status}
