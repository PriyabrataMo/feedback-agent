"""`python -m app.worker`: the delivery worker process. Run as many as the queue needs."""

import asyncio
import json
import logging
import os
import signal
import sys

import httpx

from ..config import Settings
from ..integrations.worker import DeliveryWorker
from ..state import open_services

HEARTBEAT = os.environ.get("WORKER_HEARTBEAT", "/tmp/showbug-worker.alive")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        try:
            fields = json.loads(message)
        except ValueError:
            fields = {"msg": message}
        if not isinstance(fields, dict):
            fields = {"msg": message}
        out = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps({**out, **fields}, default=str)


async def main() -> None:
    settings = Settings.from_env()
    if not settings.mongodb_uri:
        sys.exit("MONGODB_URI is not set")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    async with httpx.AsyncClient(timeout=20) as client:
        factory = lambda s: DeliveryWorker(s, client=client, heartbeat=HEARTBEAT)  # noqa: E731
        async with open_services(settings, worker=factory) as services:
            await services.worker.start()
            logging.getLogger("showbug.deliveries").info(
                json.dumps({"msg": "worker started", "concurrency": settings.worker_concurrency})
            )
            await stop.wait()
            await services.worker.stop()


if __name__ == "__main__":
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    asyncio.run(main())
