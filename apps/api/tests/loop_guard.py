"""
`loop_never_blocks`: fails the test if the event loop was held for more than `limit` seconds at a time while it
was open. A heartbeat wakes every few milliseconds and measures how late it woke. (asyncio's debug mode names
the slow callback instead, but it records a traceback for every callback, which is itself slow.)
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator

LIMIT = 0.1
BEAT = 0.005


@contextlib.asynccontextmanager
async def loop_never_blocks(limit: float = LIMIT) -> AsyncIterator[None]:
    loop = asyncio.get_running_loop()
    worst = 0.0

    async def beat() -> None:
        nonlocal worst
        while True:
            before = loop.time()
            await asyncio.sleep(BEAT)
            worst = max(worst, loop.time() - before - BEAT)

    heart = asyncio.create_task(beat())
    await asyncio.sleep(0)
    try:
        yield
        await asyncio.sleep(BEAT * 2)  # the heartbeat sees a hold at the very end too
    finally:
        heart.cancel()
        await asyncio.gather(heart, return_exceptions=True)
    assert worst < limit, f"the event loop was blocked for {worst * 1000:.0f} ms"
