"""Operator commands: `python -m app.cli migrate` brings the database schema up to date."""

import asyncio
import sys

from .config import Settings
from .db import Mongo


async def migrate() -> None:
    settings = Settings.from_env()
    if not settings.mongodb_uri:
        sys.exit("MONGODB_URI is not set")
    async with await Mongo.connect(settings.mongodb_uri, settings.mongodb_db) as mongo:
        print(f"{settings.mongodb_db}: migrations applied: {await mongo.migrate()}")


if __name__ == "__main__":
    if sys.argv[1:] != ["migrate"]:
        sys.exit("usage: python -m app.cli migrate")
    asyncio.run(migrate())
