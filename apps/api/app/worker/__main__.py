"""`python -m app.worker`: the delivery worker process. Run as many as the queue needs."""

import asyncio
import json
import logging
import os
import signal
import sys

import httpx

from .. import logs
from ..config import Settings
from ..integrations.worker import DeliveryWorker
from ..state import open_services

HEARTBEAT = os.environ.get("WORKER_HEARTBEAT", "/tmp/showbug-worker.alive")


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
    logs.configure()  # the same JSON lines as the API (app/logs.py)
    asyncio.run(main())
