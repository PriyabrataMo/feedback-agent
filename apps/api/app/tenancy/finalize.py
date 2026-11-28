"""
Finalising a recording: when a session is over, its video chunks become one object and its replay segments
another, so the dashboard reads two objects (or is handed links to them) instead of listing the bucket and
joining a hundred pieces on every Range request.

    <session>/final/media.webm        the chunks laid end to end. A recorder's first chunk holds the header and
                                      the rest continue it, so concatenation is the whole job.
    <session>/final/events.json.gz    one JSON array of the replay events, gzip-compressed, stored with
                                      `Content-Encoding: gzip` so a browser unpacks it on its own.

The order is what makes a retry safe: write the objects (the same keys every time), record them on the session
row, and only then, when `FINALIZE_DROP_SOURCES` is on, delete the chunks and segments they replace. A job that
dies anywhere is run again and ends in the same place. The originals stay by default: the build that was running
before this one reads them, and a rollback must not leave a recording it cannot play. Sessions that ended before
this existed have no `final` and are served from their chunks.

Nothing is held in memory but one piece at a time: a recording is spooled to a temporary file and uploaded from
there, and at most `SLOTS` recordings are finalised at once in a process.
"""

import asyncio
import contextlib
import tempfile
import zlib
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import IO, Any, Final

from ..http import parse_json
from ..state import Services
from .jobs import JobError
from .media import MEDIA_TYPES
from .scope import ProjectScope
from .storage import TenantStorage

SLOTS: Final = 2
_slots = asyncio.Semaphore(SLOTS)


@contextlib.asynccontextmanager
async def _spool() -> AsyncIterator[IO[bytes]]:
    # Every file call is made in a thread: the event loop serves the worker's other jobs meanwhile.
    tmp = await asyncio.to_thread(tempfile.TemporaryFile)
    try:
        yield tmp
    finally:
        await asyncio.to_thread(tmp.close)


def _is_event(line: bytes) -> bool:
    """One stored line that is a JSON object. A torn or stray line is skipped, so it cannot break the replay."""
    try:
        return isinstance(parse_json(line), dict)
    except ValueError:
        return False


async def _stitch_media(
    storage: TenantStorage, session_id: str, chunks: list[tuple[str, int]]
) -> dict[str, Any]:
    ext = chunks[0][0].rpartition(".")[
        2
    ]  # a recorder makes one kind; a stray other one is left out
    parts = [(key, size) for key, size in chunks if key.endswith(f".{ext}")]
    expected = sum(size for _, size in parts)
    async with _spool() as tmp:
        written = 0
        for key, size in parts:
            async for piece in storage.read_range(key, 0, size - 1):
                written += await asyncio.to_thread(tmp.write, piece)
        if written != expected:
            raise JobError("a video chunk changed while it was read")
        key = storage.final_media_key(session_id, ext)
        await storage.put_file(key, tmp, MEDIA_TYPES[ext])
    return {"key": key, "bytes": written, "type": MEDIA_TYPES[ext], "chunks": len(parts)}


async def _compact_events(
    storage: TenantStorage, session_id: str, segments: list[str]
) -> dict[str, Any]:
    gzip = zlib.compressobj(wbits=31)  # 31: the gzip framing
    async with _spool() as tmp:

        async def put(data: bytes) -> None:
            await asyncio.to_thread(lambda: tmp.write(gzip.compress(data)))

        await put(b"[")
        sep, count = b"", 0
        for key in segments:
            body = await storage.get_object(key) or b""
            if lines := [line for line in body.split(b"\n") if _is_event(line)]:
                await put(sep + b",".join(lines))
                sep, count = b",", count + len(lines)
        await put(b"]")

        def finish() -> int:
            tmp.write(gzip.flush())
            return tmp.tell()

        size = await asyncio.to_thread(finish)
        key = storage.final_events_key(session_id)
        await storage.put_file(key, tmp, "application/json", content_encoding="gzip")
    return {"key": key, "bytes": size, "events": count, "segments": len(segments)}


async def stitch(storage: TenantStorage, row: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """Writes the two objects and returns what to record on the session."""
    prefix = f"{row['prefix']}/"
    chunks = [(k, size) for k, size in await storage.list_sizes(f"{prefix}media/") if size > 0]
    segments = await storage.list(f"{prefix}events/")
    return {
        "at": now,
        "media": await _stitch_media(storage, row["_id"], chunks) if chunks else None,
        "events": await _compact_events(storage, row["_id"], segments) if segments else None,
    }


async def run(services: Services, doc: Mapping[str, Any]) -> bool:
    """The `finalize` job (app/tenancy/jobs.py)."""
    scope = ProjectScope.of_row(doc)
    sessions = services.mongo.project(scope).coll("sessions")
    row = await sessions.find_one({"_id": doc["session_id"]})
    if row is None:
        return True  # deleted since it ended: nothing left to finalise
    if row["status"] == "active":
        raise JobError("the session is still recording")
    storage = TenantStorage(services.storage, scope)
    if row.get("final") is None:
        async with _slots:
            final = await stitch(storage, row, services.clock.now())
        await sessions.update_one({"_id": row["_id"]}, {"$set": {"final": final}})
    if (
        services.settings.finalize_drops_sources
    ):  # the recording is two objects now: the pieces can go
        for part in ("media", "events"):
            await storage.purge(f"{row['prefix']}/{part}/")
    return True
