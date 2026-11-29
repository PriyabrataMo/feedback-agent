"""
CPU-heavy steps (parsing or re-encoding a body of up to a megabyte) run here, in a few threads of their own,
so the event loop keeps serving meanwhile and a burst of them cannot take the threads file and S3 calls use.
"""

import asyncio
import contextvars
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Final

from .http import parse_json

THREADS: Final = 4
_pool = ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="cpu")


async def off_loop[T](fn: Callable[..., T], /, *args: Any) -> T:
    run = functools.partial(contextvars.copy_context().run, fn, *args)
    return await asyncio.get_running_loop().run_in_executor(_pool, run)


def _is_object(line: bytes) -> bool:
    try:
        return isinstance(parse_json(line), dict)
    except ValueError:
        return False


def json_objects(body: bytes) -> tuple[bytes, int]:
    """
    The lines of stored NDJSON that are JSON objects, joined with commas, and how many there are. A torn or
    stray line is skipped, so it cannot break the replay.
    """
    lines = [line for line in body.split(b"\n") if _is_object(line)]
    return b",".join(lines), len(lines)
