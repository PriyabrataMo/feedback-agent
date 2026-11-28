"""
Operator commands:
  python -m app.cli migrate                                    bring the database schema up to date
  python -m app.cli import-env-destination <org_id> <project>  turn LINEAR_*/TICKET_WEBHOOK_* into a destination
"""

import asyncio
import os
import sys

from .config import Settings
from .db import Mongo
from .state import open_services


async def migrate() -> None:
    settings = Settings.from_env()
    if not settings.mongodb_uri:
        sys.exit("MONGODB_URI is not set")
    async with await Mongo.connect(settings.mongodb_uri, settings.mongodb_db) as mongo:
        print(f"{settings.mongodb_db}: migrations applied: {await mongo.migrate()}")
        if settings.waitlist_db:
            print(
                f"{settings.waitlist_db}: {await mongo.waitlist(settings.waitlist_db).ensure_indexes()}"
            )


async def import_env_destination(org_id: str, project_id: str) -> None:
    from .integrations.manage import import_env

    async with open_services(Settings.from_env()) as services:
        print(await import_env(services, org_id, project_id, os.environ))


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["migrate"]:
        asyncio.run(migrate())
    elif len(args) == 3 and args[0] == "import-env-destination":
        asyncio.run(import_env_destination(args[1], args[2]))
    else:
        sys.exit(__doc__)
