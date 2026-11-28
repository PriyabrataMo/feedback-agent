import json
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..sessions import Session
from ..storage import storage_for

# Dashboard data + dev playback. No auth yet, so these are 404 in production; dashboard auth
# (docs/architecture.md) replaces this guard.
router = APIRouter(prefix="/api/v1")


def _dev_only(request: Request) -> None:
    if request.app.state.settings.is_production:
        raise HTTPException(404)


def _session_or_404(request: Request, session_id: str) -> Session:
    _dev_only(request)
    session = request.app.state.store.get(session_id)
    if session is None:
        raise HTTPException(404)
    return session


@router.get("/admin/sessions")
async def list_sessions(request: Request):
    _dev_only(request)
    return [s.to_api() for s in request.app.state.store.list()]


async def detail_of(request: Request, session: Session) -> dict:
    storage = storage_for(request.app.state.local_storage, session.project_id)
    media = await storage.list(f"{session.prefix}/media")
    events = await storage.list(f"{session.prefix}/events")
    return {**session.to_api(), "mediaChunks": len(media), "replaySegments": len(events)}


@router.get("/admin/sessions/{session_id}")
async def session_detail(session_id: str, request: Request):
    return await detail_of(request, _session_or_404(request, session_id))


async def events_of(request: Request, session: Session) -> list[dict]:
    """The rrweb events of every stored NDJSON segment, in segment order."""
    storage = storage_for(request.app.state.local_storage, session.project_id)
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


@router.get("/admin/sessions/{session_id}/events")
async def session_events(session_id: str, request: Request):
    """
    Dashboard replay: the rrweb events of every stored NDJSON segment, concatenated in segment order
    as one JSON array (empty when nothing was recorded). The dashboard fetches this straight from the
    browser, so the Origin is reflected for allow-listed project origins only (dev-only like its siblings).
    """
    session = _session_or_404(request, session_id)
    events = await events_of(request, session)
    headers = {"Cache-Control": "no-store", "Vary": "Origin"}
    origin = request.headers.get("origin")
    if origin and origin in request.app.state.projects.all_origins():
        headers["Access-Control-Allow-Origin"] = origin
    return JSONResponse(events, headers=headers)


async def media_of(request: Request, session: Session) -> Response:
    """One stream stitched from the session's chunks, with byte ranges so a player can seek."""
    storage = storage_for(request.app.state.local_storage, session.project_id)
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


@router.get("/sessions/{session_id}/media")
async def stitched_media(session_id: str, request: Request):
    """
    Dashboard playback: stitches the per-chunk objects back into one stream. MediaRecorder chunks
    from a single recording concatenate byte-for-byte into a valid file. Production playback uses a
    worker-finalised object behind a presigned GET.
    """
    return await media_of(request, _session_or_404(request, session_id))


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
