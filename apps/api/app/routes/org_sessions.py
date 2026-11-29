"""
An organisation's recorded sessions, for its members.

A dashboard project's sessions live in MongoDB and are read through the org's scoped view, so a session
of another organisation is a 404, the same as one that does not exist.
"""

import asyncio
import zlib
from collections.abc import AsyncIterator, Awaitable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from .. import api_docs as docs
from .. import pagination
from ..api_models import (
    BulkUpdated,
    BulkUpdateSessionsBody,
    SessionDetail,
    SessionFacets,
    Sessions,
    SessionTriage,
    TicketRetry,
    TriageCounts,
    UpdateSessionBody,
)
from ..db import Contains, Unavailable
from ..http import parse_json
from ..insights import facets
from ..integrations import summary
from ..integrations.manage import retry_session, tickets_of, tickets_on_the_way
from ..sessions import DRAFT_FIELDS, Session
from ..state import ServicesDep
from ..storage import StorageProvider, storage_for
from ..tenancy import deletion, triage
from ..tenancy import projects as projects_logic
from ..tenancy.errors import Invalid, NotFound
from ..tenancy.ids import is_id
from ..tenancy.recordings import session_of
from ..tenancy.scope import ProjectScope
from .deps import (
    ActorDep,
    Body,
    IntegrationsWrite,
    SessionsDelete,
    SessionsPage,
    SessionsRead,
    SessionsWrite,
    no_store,
)

router = APIRouter(prefix="/api/v1/orgs/{org_id}/sessions", dependencies=[Depends(no_store)])

# How long a link to a recording in storage stays valid. A player may sit paused, and the browser reuses the
# link for every seek, so it is an hour; the link is signed for one object and nothing else.
LINK_SECONDS = 3600
Redirect = Annotated[
    bool,
    Query(
        description="`true`: a finished recording is answered with `307` to a short-lived link to the file in "
        "storage, so it never passes through this server, when the server is set to hand those out. "
        "Anything else is streamed as usual."
    ),
]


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
    # A finalised session was counted when it was finalised: no need to list the bucket.
    if (final := session.final) is not None:
        return {
            **session.to_api(),
            "mediaChunks": (final.get("media") or {}).get("chunks", 0),
            "replaySegments": (final.get("events") or {}).get("segments", 0),
        }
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


async def _final_events(storage: StorageProvider, key: str, size: int) -> AsyncIterator[bytes]:
    """The compacted events (one gzip object, tenancy/finalize.py) unpacked a piece at a time."""
    unpack = zlib.decompressobj(wbits=31)
    async for piece in storage.read_range(key, 0, size - 1):
        if out := unpack.decompress(piece):
            yield out
    if tail := unpack.flush():
        yield tail


async def _link(
    request: Request, storage: StorageProvider, stored: Mapping[str, Any]
) -> Response | None:
    """A 307 to a short-lived signed link to the object, if this server is set to hand those out (PLAYBACK_DIRECT)."""
    if not request.app.state.settings.playback_direct:
        return None
    url = await storage.presign_get(stored["key"], expires_in_sec=LINK_SECONDS)
    if not url.startswith(("https://", "http://")):
        return None  # the dev disk's link is relative to this server: no browser could use it from the dashboard
    return Response(status_code=307, headers={"Location": url, "Cache-Control": "no-store"})


async def events_of(request: Request, session: Session, direct: bool = False) -> Response:
    """
    The rrweb events as one JSON array. A finalised session has them in one object: handed over as a link
    when `direct` and the server allows it, else unpacked here. Older ones are joined from their NDJSON segments.
    """
    storage = _storage(request, session)
    if session.final is not None:
        final = session.final.get("events")
        if final and direct and (link := await _link(request, storage, final)):
            return link
        body = _final_events(storage, final["key"], final["bytes"]) if final else iter([b"[]"])
    else:
        body = _events(storage, await storage.list(f"{session.prefix}/events"))
    return StreamingResponse(
        body, media_type="application/json", headers={"Cache-Control": "no-store"}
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


async def media_of(request: Request, session: Session, direct: bool = False) -> Response:
    """
    One stream with byte ranges so a player can seek, never joined in memory. A finalised session has its
    recording in one object: handed over as a link when `direct` and the server allows it, else read from it in
    ranges. Older ones are laid out from their chunks.
    """
    storage = _storage(request, session)
    if session.final is not None:
        final = session.final.get("media")
        if final is None:
            raise HTTPException(404, "no media")
        if direct and (link := await _link(request, storage, final)):
            return link
        chunks, media_type = [(final["key"], final["bytes"])], final["type"]
    else:
        chunks = await storage.list_sizes(f"{session.prefix}/media")
        if not chunks:
            raise HTTPException(404, "no media")
        media_type = "video/mp4" if chunks[0][0].endswith(".mp4") else "video/webm"
    total = sum(size for _, size in chunks)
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
        "triage",
        "assignee_id",
        "priority",
        "env",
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
        "one project, narrowed by status, triage state, assignee, priority, start time and a text search. "
        "Page with `limit` and `cursor`. "
        "The first page also says how many sessions match, counted up to 1,000. Each session carries its "
        "transcript, summary, reproduction steps, ticket status and environment (`env`: browser, OS, "
        "device, release, environment, page). The environment filters are exact matches; "
        "`listSessionFacets` lists the values there are.",
    ),
)
async def list_sessions(
    services: ServicesDep,
    access: SessionsRead,
    actor: ActorDep,
    project_ids: ProjectIds,
    page: SessionsPage,
    facet: facets.FacetFilter,
    project: Annotated[str | None, Query(description="Only this project's sessions.")] = None,
    status: Annotated[
        Literal["active", "ended", "abandoned"] | None,
        Query(description="Only sessions in this state."),
    ] = None,
    triage_state: Annotated[
        Literal["new", "triaged", "in_progress", "resolved", "ignored", "open"] | None,
        Query(
            alias="triage",
            description="Only sessions in this triage state. `open` is every state that still needs "
            "someone: new, triaged and in_progress.",
        ),
    ] = None,
    assignee: Annotated[
        str | None,
        Query(
            max_length=64,
            description="Only sessions this member has: a user id, `me` for the caller, or `none` for "
            "sessions nobody has.",
        ),
    ] = None,
    priority: Annotated[
        Literal["urgent", "high", "medium", "low", "none"] | None,
        Query(description="Only sessions with this priority, or `none` for those without one."),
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
    filter_: dict[str, Any] = {"project_id": {"$in": project_ids}, **facet}
    if status is not None:
        # A cancelled session reads as abandoned (tenancy/recordings.py).
        filter_["status"] = {"$in": ["abandoned", "cancelled"]} if status == "abandoned" else status
    if triage_state is not None:
        filter_["triage"] = triage.triage_filter(triage_state)
    if assignee is not None:
        if assignee not in ("me", "none") and not is_id(assignee):
            raise Invalid("invalid_assignee")
        # A session nobody has carries no `assignee_id` or a null one: both are what `None` matches.
        filter_["assignee_id"] = (
            actor.user_id if assignee == "me" else None if assignee == "none" else assignee
        )
    if priority is not None:
        filter_["priority"] = None if priority == "none" else priority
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
    "/counts",
    **docs.op(
        "getSessionTriageCounts",
        "Count the sessions that need triage",
        tag=docs.SESSIONS,
        ok=TriageCounts,
        description="How many sessions are still `new`, and how many open ones (new, triaged or in_progress) "
        "are assigned to the caller, each counted up to 1,000.",
    ),
)
async def triage_counts(
    services: ServicesDep, access: SessionsRead, actor: ActorDep, project_ids: ProjectIds
) -> dict[str, Any]:
    return await triage.counts(services, access, actor, project_ids)


@router.post(
    "/bulk",
    **docs.op(
        "bulkUpdateSessions",
        "Triage several sessions at once",
        tag=docs.SESSIONS,
        ok=BulkUpdated,
        body=BulkUpdateSessionsBody,
        description="Gives up to 100 sessions the same triage state, assignee or priority. Send only what "
        "changes; `null` clears the assignee or the priority. Ids that are not this organisation's are "
        "listed in `missing` and nothing is done for them. Each change is in the audit log.",
    ),
)
async def bulk_update_sessions(
    body: Body, services: ServicesDep, access: SessionsWrite, actor: ActorDep
) -> dict[str, Any]:
    return await triage.update_many(services, actor, access, body)


@router.get(
    "/facets",
    **docs.op(
        "listSessionFacets",
        "Count sessions by environment",
        tag=docs.INSIGHTS,
        ok=SessionFacets,
        description="The most common browsers, operating systems, devices, releases, environments, "
        "sites, pages, users and accounts among the sessions started in the last `days`, most common "
        "first. Narrow it with the same exact-match filters as `listSessions`; pass a value back to "
        "`listSessions` to see those sessions.",
    ),
)
async def session_facets(
    services: ServicesDep,
    project_ids: ProjectIds,
    access: SessionsRead,
    facet: facets.FacetFilter,
    project: Annotated[str | None, Query(description="Only this project's sessions.")] = None,
    days: Annotated[int, Query(ge=1, le=90, description="How many days back, 1 to 90.")] = 30,
    limit: Annotated[int, Query(ge=1, le=50, description="Values per facet, 1 to 50.")] = 10,
) -> dict[str, Any]:
    if project is not None:
        if project not in project_ids:
            raise Invalid("invalid_project")
        project_ids = [project]
    since = services.clock.now() - timedelta(days=days)
    base = {"project_id": {"$in": project_ids}, "started_at": {"$gte": since}, **facet}
    sessions = services.mongo.org(access.scope).coll("sessions")
    total = await sessions.count(base, limit=COUNT_CAP)
    return {
        "days": days,
        "total": total,
        "facets": await facets.facet_counts(sessions, base, limit),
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
    # Counted before the issues are listed: a tracker that lands in between is then in both, never in neither.
    # In neither, the page would see nothing left to wait for and stop looking with that issue missing.
    pending = await tickets_on_the_way(services, access, session)
    detail["tickets"] = await tickets_of(services, access, session)
    detail["ticketsPending"] = pending
    if session.summary_status == "pending":
        # Ended without a draft (a restart lost it, or it predates this): make it now and say so.
        summary.start(
            request.app.state, ProjectScope(access.scope.org_id, session.project_id), session.id
        )
    return detail


@router.patch(
    "/{session_id}",
    **docs.op(
        "updateSession",
        "Triage a session",
        tag=docs.SESSIONS,
        ok=SessionTriage,
        body=UpdateSessionBody,
        description="Sets where the session stands (`triage`), who has it (`assigneeId`, a member's user id) "
        "and how urgent it is (`priority`). Send only what changes; `null` clears the assignee or the "
        "priority. Each field that really changes is in the audit log.",
    ),
)
async def update_session(
    session_id: str, body: Body, services: ServicesDep, access: SessionsWrite, actor: ActorDep
) -> dict[str, Any]:
    return await triage.update(services, actor, access, session_id, body)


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
    session_id: str,
    request: Request,
    services: ServicesDep,
    access: SessionsRead,
    redirect: Redirect = False,
) -> Response:
    return await events_of(request, await _owned(services, access, session_id), redirect)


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
    session_id: str,
    request: Request,
    services: ServicesDep,
    access: SessionsRead,
    redirect: Redirect = False,
) -> Response:
    return await media_of(request, await _owned(services, access, session_id), redirect)


@router.post(
    "/{session_id}/ticket/retry",
    **docs.op(
        "retrySessionTickets",
        "Retry a session's failed ticket deliveries",
        tag=docs.SESSIONS,
        ok=TicketRetry,
        description="Queues the session's dead deliveries again, makes the ones waiting for a later try "
        "due now (not those of a paused integration), and a first delivery to each active or "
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
