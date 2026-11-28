"""
Operator commands:
  python -m app.cli migrate                                    bring the database schema up to date
  python -m app.cli import-env-destination <org_id> <project>  turn LINEAR_*/TICKET_WEBHOOK_* into a destination
  python -m app.cli restore-org <org_id>                       bring back an organisation that is waiting to be purged
  python -m app.cli restore-project <org_id> <project_id>      bring back a project that is waiting to be purged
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


async def restore_org(org_id: str) -> None:
    from .tenancy import lifecycle

    async with open_services(Settings.from_env()) as services:
        back = await lifecycle.cancel_deletion(services, org_id)
        print(
            f"{org_id}: {'active again' if back else 'is not waiting to be purged (or does not exist)'}"
        )


async def restore_project(org_id: str, project_id: str) -> None:
    from .tenancy import project_deletion

    async with open_services(Settings.from_env()) as services:
        back = await project_deletion.cancel_deletion(services, org_id, project_id)
        print(
            f"{project_id}: {'back as it was' if back else 'is not waiting to be purged (or does not exist)'}"
        )


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["migrate"]:
        asyncio.run(migrate())
    elif len(args) == 3 and args[0] == "import-env-destination":
        asyncio.run(import_env_destination(args[1], args[2]))
    elif len(args) == 2 and args[0] == "restore-org":
        asyncio.run(restore_org(args[1]))
    elif len(args) == 3 and args[0] == "restore-project":
        asyncio.run(restore_project(args[1], args[2]))
    else:
        sys.exit(__doc__)
