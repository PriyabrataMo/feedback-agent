"""
Operator commands:
  python -m app.cli gen-key                                    print a new key for SECRETS_KEY (nothing else)
  python -m app.cli migrate                                    bring the database schema up to date
  python -m app.cli import-env-destination <org_id> <project>  turn LINEAR_*/TICKET_WEBHOOK_* into a destination
  python -m app.cli adopt-connections                          run migration 0007's backfill again (idempotent)
  python -m app.cli restore-org <org_id>                       bring back an organisation that is waiting to be purged
"""

import asyncio
import os
import sys

from .config import Settings
from .db import Mongo
from .state import open_services


def gen_key() -> None:
    """A new Fernet key for SECRETS_KEY, on stdout. It reads no settings and touches no database."""
    from .tenancy.secretbox import SecretBox

    print(SecretBox.generate_key())


async def migrate() -> None:
    settings = Settings.from_env()
    if not settings.mongodb_uri:
        sys.exit("MONGODB_URI is not set")
    async with await Mongo.connect(settings.mongodb_uri, settings.mongodb_db) as mongo:
        print(f"{settings.mongodb_db}: migrations applied: {await mongo.migrate()}")


async def adopt_connections(settings: Settings) -> None:
    """
    Gives a connection to each Linear and GitHub destination that has none: one the previous build made after
    0007 ran, or one whose secret did not open then. Run it with the API's env file (its SECRETS_KEY).
    """
    from .db.migrations.m0007_connections import adopt

    if not settings.mongodb_uri:
        sys.exit("MONGODB_URI is not set")
    async with await Mongo.connect(settings.mongodb_uri, settings.mongodb_db) as mongo:
        if dict(await mongo.migration_status()).get("0007") != "applied":
            sys.exit("migration 0007 is not applied: run `python -m app.cli migrate`")
        print(f"{settings.mongodb_db}: {await mongo.rerun_backfill(adopt)}")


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


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["gen-key"]:
        gen_key()
    elif args == ["migrate"]:
        asyncio.run(migrate())
    elif args == ["adopt-connections"]:
        asyncio.run(adopt_connections(Settings.from_env()))
    elif len(args) == 3 and args[0] == "import-env-destination":
        asyncio.run(import_env_destination(args[1], args[2]))
    elif len(args) == 2 and args[0] == "restore-org":
        asyncio.run(restore_org(args[1]))
    else:
        sys.exit(__doc__)
