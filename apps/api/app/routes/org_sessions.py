"""
An organisation's recorded sessions, for its members.

A dashboard project's sessions live in MongoDB and are read through the org's scoped view, so a session
of another organisation is a 404, the same as one that does not exist.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from .. import api_docs as docs
from .. import pagination
from ..api_models import SessionDetail, Sessions, TicketRetry
from ..db import Contains, Unavailable
from ..http import parse_json
from ..integrations import summary
from ..integrations.manage import retry_session, tickets_of, tickets_on_the_way
from ..sessions import DRAFT_FIELDS, Session
from ..state import ServicesDep
from ..storage import StorageProvider, storage_for
from ..tenancy import deletion
from ..tenancy import projects as projects_logic
from ..tenancy.errors import Invalid, NotFound
from ..tenancy.recordings import session_of
from ..tenancy.scope import ProjectScope
from .deps import ActorDep, IntegrationsWrite, SessionsDelete, SessionsPage, SessionsRead, no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}/sessions", dependencies=[Depends(no_store)])


async def _project_ids(services: ServicesDep, access: SessionsRead) -> list[str]:
    return [project["id"] for project in await projects_logic.list_projects(services, access)]


ProjectIds = Annotated[list[str], Depends(_project_ids)]


async def _owned(services: ServicesDep, access: SessionsRead, session_id: str) -> Session:
    row = await services.mongo.org(access.scope).coll("sessions").find_one({"_id": session_id})
    if row is None:
        raise NotFound()
    return session_of(row)


def _storage(request: Request, session: Session) -> StorageProvider:
    return storage_for(
        request.app.state.local_storage,
        session.project_id,
        settings=request.app.state.settings,
    )


async def detail_of(request: Request, session: Session) -> dict:
    storage = _storage(request, session)
    media, events = await asyncio.gather(
        storage.list(f"{session.prefix}/media"), storage.list(f"{session.prefix}/events")
    )
    return {**session.to_api(), "mediaChunks": len(media), "replaySegments": len(events)}


def _is_event(line: bytes) -> bool:
    """One stored line that is a JSON object. A torn or stray line is skipped, so it cannot break the replay."""
    try:
        return isinstance(parse_json(line), dict)
    except ValueError:
        return False


async def _events(storage: StorageProvider, keys: list[str]) -> AsyncIterator[bytes]:
    """A JSON array of the events, one segment (at most 1 MB) in memory at a time."""
    yield b"["
    sep = b""
    for key in keys:
        body = await storage.get_object(key) or b""
        if lines := [line for line in body.split(b"\n") if _is_event(line)]:
            yield sep + b",".join(lines)
            sep = b","
    yield b"]"


async def events_of(request: Request, session: Session) -> Response:
    """The rrweb events of every stored NDJSON segment, in segment order, streamed as one JSON array."""
    storage = _storage(request, session)
    keys = await storage.list(f"{session.prefix}/events")
    return StreamingResponse(
        _events(storage, keys),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


async def _media(
    storage: StorageProvider, chunks: list[tuple[str, int]], start: int, end: int
) -> AsyncIterator[bytes]:
    """Bytes `start` to `end` of the chunks laid end to end, read from storage a piece at a time."""
    offset = 0
    for key, size in chunks:
        first, last = max(start, offset), min(end, offset + size - 1)
        if first <= last:
            async for piece in storage.read_range(key, first - offset, last - offset):
                yield piece
        offset += size
        if offset > end:
            return


async def media_of(request: Request, session: Session) -> Response:
    """One stream laid out from the session's chunks, with byte ranges so a player can seek. Never joined in memory."""
    storage = _storage(request, session)
    chunks = await storage.list_sizes(f"{session.prefix}/media")
    if not chunks:
        raise HTTPException(404, "no media")
    total = sum(size for _, size in chunks)
    media_type = "video/mp4" if chunks[0][0].endswith(".mp4") else "video/webm"
    # Byte ranges: without them <video> can't seek (transcript click-to-seek in the dashboard).
    rng = _parse_range(request.headers.get("range"), total)
    if rng == "invalid":
        return Response(status_code=416, headers={"Content-Range": f"bytes */{total}"})
    start, end = (0, total - 1) if rng is None else rng
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Cache-Control": "no-store",
    }
    if rng is not None:
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    return StreamingResponse(
        _media(storage, chunks, start, end),
        status_code=200 if rng is None else 206,
        media_type=media_type,
        headers=headers,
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


# "How many match" counts this far, then says "at least". It keeps the count cheap however large the list is.
COUNT_CAP = 1000
# A count that takes longer (a rare search over a huge range scans all of it) is left out: the rows matter more.
COUNT_SECONDS = 3
# What a search looks at in each session: its page, its summary, who reported it and its own id. It is a
# case-insensitive "contains", which no index can answer: MongoDB walks the org's sessions in started_at order
# (the 0006 indexes, narrowed by project, status and dates) and tests each until it has a page. A rare term over
# a long history can take the whole 5 s query limit and answer an error; narrowing the dates keeps it short.
SEARCH_FIELDS = ("url", "summary", "end_user.userId", "_id")
# What a row of the list reads (session_of): everything it emits, and of the stored draft only the report
# fields. The rest of the draft (the rendered ticket body), the upload counters and the deadline stay behind.
LIST_FIELDS = {
    name: 1
    for name in (
        "project_id",
        "status",
        "url",
        "user_agent",
        "end_user",
        "realtime_provider",
        "started_at",
        "ended_at",
        "prefix",
        "transcript",
        "context",
        "usage",
        "ticket_status",
        "ticket_url",
        "ticket_external_id",
        "ticket_error",
        "ticket_skip_reason",
        "summary",
        "repro_steps",
        *(f"ticket_draft.{field}" for field in DRAFT_FIELDS),
    )
}


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def _within(seconds: float, read: Awaitable[int]) -> int | None:
    """`read`'s answer, or None if it takes longer than `seconds` or the database refuses it."""
    try:
        return await asyncio.wait_for(read, seconds)
    except (TimeoutError, Unavailable):
        return None


@router.get(
    "",
    **docs.op(
        "listSessions",
        "List recorded sessions",
        tag=docs.SESSIONS,
        ok=Sessions,
        description="Newest first (`order=asc` for oldest first), across the organisation's projects or "
        "one project, narrowed by status, start time and a text search. Page with `limit` and `cursor`. "
        "The first page also says how many sessions match, counted up to 1,000. Each session carries its "
        "transcript, summary, reproduction steps and ticket status.",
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
    q: Annotated[
        str | None,
        Query(
            max_length=100,
            description="Only sessions whose page address, summary, reporter id or session id contains "
            "this text, ignoring case.",
        ),
    ] = None,
    started_from: Annotated[
        datetime | None,
        Query(
            alias="from",
            description="Only sessions started at or after this time (ISO 8601; no offset means UTC).",
        ),
    ] = None,
    started_to: Annotated[
        datetime | None,
        Query(alias="to", description="Only sessions started before this time (ISO 8601)."),
    ] = None,
    order: Annotated[
        Literal["asc", "desc"],
        Query(description="`desc` is newest first (the default), `asc` oldest first."),
    ] = "desc",
) -> dict[str, Any]:
    if project is not None:
        if project not in project_ids:
            raise Invalid("invalid_project")
        project_ids = [project]
    filter_: dict[str, Any] = {"project_id": {"$in": project_ids}}
    if status is not None:
        # A cancelled session reads as abandoned (tenancy/recordings.py).
        filter_["status"] = {"$in": ["abandoned", "cancelled"]} if status == "abandoned" else status
    if started_from is not None or started_to is not None:
        filter_["started_at"] = {
            **({"$gte": _utc(started_from)} if started_from is not None else {}),
            **({"$lt": _utc(started_to)} if started_to is not None else {}),
        }
    text = "".join(c for c in q or "" if c.isprintable()).strip()
    contains = Contains(text, SEARCH_FIELDS) if text else None
    newest = order == "desc"
    way = -1 if newest else 1
    sessions = services.mongo.org(access.scope).coll("sessions")
    # The count belongs to the query, not to a page of it: only the first page asks, alongside the rows.
    counting = (
        asyncio.create_task(
            _within(COUNT_SECONDS, sessions.count(filter_, limit=COUNT_CAP, contains=contains))
        )
        if page.after is None
        else None
    )
    rows = await sessions.find(
        {**filter_, **pagination.after_filter("started_at", page, newest_first=newest)},
        limit=page.limit + 1,
        sort=[("started_at", way), ("_id", way)],
        contains=contains,
        projection=LIST_FIELDS,
    )
    total = await counting if counting is not None else None
    rows, cursor = pagination.window(rows, page, "started_at")
    return {
        "sessions": [session_of(row).to_api() for row in rows],
        "nextCursor": cursor,
        "total": total,
        "totalCapped": None if total is None else total >= COUNT_CAP,
    }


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
    session = await _owned(services, access, session_id)
    detail = await detail_of(request, session)
    detail["tickets"] = await tickets_of(services, access, session)
    detail["ticketsPending"] = await tickets_on_the_way(services, access, session)
    if session.summary_status == "pending":
        # Ended without a draft (a restart lost it, or it predates this): make it now and say so.
        summary.start(
            request.app.state, ProjectScope(access.scope.org_id, session.project_id), session.id
        )
    return detail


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
) -> Response:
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
        description="Queues the session's dead deliveries again, and a first delivery to each active or "
        "paused integration it was never sent to (it ended before that was connected). The saved draft is "
        "reused, so nothing is re-summarised.",
    ),
)
async def retry_ticket(
    session_id: str, services: ServicesDep, access: IntegrationsWrite
) -> dict[str, Any]:
    """Queue what this session has not reached. The saved draft is reused, so nothing is re-summarised."""
    session = await _owned(services, access, session_id)
    queued = await retry_session(services, access, session)
    services.worker.wake()
    status = (await _owned(services, access, session_id)).ticket_status
    return {"ticketStatus": status, "queued": queued}


@router.delete(
    "/{session_id}",
    **docs.op(
        "deleteSession",
        "Delete a session",
        tag=docs.SESSIONS,
        status=204,
        destructive=True,
        description="Permanently deletes the session: its recording, page replay, transcript, summary and "
        "delivery log. Tickets already created in Linear or GitHub, and webhooks already sent, are not "
        "touched. For signed-in admins and owners; an API token cannot do this. If the recordings cannot "
        "be reached the answer is 502 `storage_unavailable`, nothing is deleted, and the same request "
        "can be sent again. A session still recording is stopped first (it reads as `abandoned` if the "
        "delete then fails), and its storage is swept once more about six minutes later for a chunk that "
        "was already uploading; if the API restarts inside those minutes such a chunk can stay in storage, "
        "with nothing pointing to it, until its project or organisation is deleted or storage retention "
        "expires it.",
    ),
)
async def delete_session(
    session_id: str,
    request: Request,
    services: ServicesDep,
    access: SessionsDelete,
    actor: ActorDep,
) -> None:
    session = await _owned(services, access, session_id)
    await deletion.delete_session(services, actor, access, _storage(request, session), session)
    request.app.state.reaper.hang_up(session_id)  # its realtime call, if one is still open
