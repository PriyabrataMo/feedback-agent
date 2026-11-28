"""
Hangs realtime calls up when their session is over. Audio goes straight between the browser and the model
provider, so a tampered page could keep a call open for as long as the provider allows: only a hang-up from
here bounds it. One timer per call ends it at the session's deadline; `/end`, a deleted session and a
shutdown end it at once.

The timers live in this process. A call still open across an API restart is bounded only by the provider's
own limit (the shutdown hang-up covers an orderly restart, not a crash).
"""

import asyncio
import logging

from . import RealtimeProvider


class CallReaper:
    def __init__(
        self,
        provider: RealtimeProvider,
        log: logging.Logger,
        *,
        retry_delays: tuple[float, ...] = (1.0, 3.0),
    ):
        self._provider, self._log, self._retry_delays = provider, log, retry_delays
        self._open: dict[
            str, tuple[str, asyncio.TimerHandle]
        ] = {}  # session id -> (call id, timer)
        self._tasks: set[asyncio.Task[None]] = set()

    def watch(self, session_id: str, call_id: str, seconds: float) -> None:
        """Hang the session's call up after `seconds`, or sooner through `hang_up`."""
        self.hang_up(session_id)
        timer = asyncio.get_running_loop().call_later(max(0.0, seconds), self.hang_up, session_id)
        self._open[session_id] = (call_id, timer)

    def hang_up(self, session_id: str) -> None:
        """End the session's call now, if it has one. Returns at once: the provider is told in the background."""
        entry = self._open.pop(session_id, None)
        if entry is None:
            return
        call_id, timer = entry
        timer.cancel()
        task = asyncio.get_running_loop().create_task(self._end(call_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def pending(self) -> list[str]:
        """The sessions whose call is still being watched."""
        return list(self._open)

    async def aclose(self) -> None:
        """Shutdown: end every call still open and wait for the provider to hear it."""
        for session_id in list(self._open):
            self.hang_up(session_id)
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _end(self, call_id: str) -> None:
        for delay in (*self._retry_delays, None):
            try:
                await self._provider.hang_up(call_id)
                return
            except Exception:
                self._log.exception("realtime hang-up failed")
                if delay is not None:
                    await asyncio.sleep(delay)
