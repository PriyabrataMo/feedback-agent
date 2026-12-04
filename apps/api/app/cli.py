"""
Operator commands:
  python -m app.cli gen-key                                    print a new key for SECRETS_KEY (nothing else)
  python -m app.cli migrate                                    bring the database schema up to date
  python -m app.cli import-env-destination <org_id> <project>  turn LINEAR_*/TICKET_WEBHOOK_* into a destination
  python -m app.cli adopt-connections                          run migration 0007's backfill again (idempotent)
  python -m app.cli restore-org <org_id>                       bring back an organisation that is waiting to be purged
  python -m app.cli set-retention <org_id> <days>              keep an organisation's sessions longer (10 to 365 days)
  python -m app.cli demo-setup <owner_email> <origin> [hours]   make the public demo's org, project and key
                                                               (docs/public-demo.md); its sessions go after `hours` (24)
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


async def set_retention(org_id: str, days: str) -> None:
    from .tenancy import lifecycle
    from .tenancy.errors import Invalid

    if not days.isdigit():
        sys.exit("days must be a whole number from 10 to 365")
    async with open_services(Settings.from_env()) as services:
        try:
            view = await lifecycle.operator_set_retention(services, org_id, int(days))
        except Invalid:
            sys.exit("days must be a whole number from 10 to 365")
    if view is None:
        sys.exit(f"{org_id}: no such organisation")
    print(f"{org_id}: sessions are kept for {view['retentionDays']} days")


async def demo_setup(email: str, origin: str, hours: str = "24") -> None:
    from .tenancy import demo
    from .tenancy.errors import DomainError

    if not hours.isdigit():
        sys.exit("hours must be a whole number")
    async with open_services(Settings.from_env()) as services:
        try:
            made = await demo.setup(
                services,
                email,
                origin,
                retention_hours=int(hours),
                # Test stacks only (refused in production): the fixed key their web app was started with.
                public_key=os.environ.get("DEMO_SETUP_KEY") or None,
            )
        except (ValueError, DomainError) as exc:
            sys.exit(f"demo-setup: {exc}")
    print(f"DEMO_ORG_ID={made['orgId']}")
    print(f"DEMO_PROJECT_ID={made['projectId']}")
    print(f"DEMO_PUBLIC_KEY={made['publicKey']}")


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
    elif len(args) == 3 and args[0] == "set-retention":
        asyncio.run(set_retention(args[1], args[2]))
    elif len(args) in (3, 4) and args[0] == "demo-setup":
        asyncio.run(demo_setup(*args[1:]))
    else:
        sys.exit(__doc__)
