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
  python -m app.cli usage-report [--period YYYY-MM] [--org ID] [--csv]   every org's usage, estimated cost and margin
  python -m app.cli usage-reconcile [--period YYYY-MM]          our voice seconds and tokens, to compare with OpenAI's
  python -m app.cli usage-backfill --since YYYY-MM-DD [--org ID]  usage events from existing sessions (idempotent)
  python -m app.cli usage-adjust <org_id> <YYYY-MM> <meter> <delta> <reason>   a correction, as a new event
  python -m app.cli plan-set <org_id> <plan>                   free, pilot, team, business or enterprise
  python -m app.cli plan-override <org_id> <key>=<value>       one entitlement for one org (`reset` removes it)
"""

import argparse
import asyncio
import csv
import os
import sys
from datetime import UTC, datetime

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


def _period(value: str | None) -> str:
    from .tenancy import usage

    if value is None:
        return usage.period_of(datetime.now(UTC))
    if not usage.is_period(value):
        sys.exit("--period must be YYYY-MM")
    return value


def _money(value: float | None) -> str:
    return "-" if value is None else f"${value:,.2f}"


async def usage_report(argv: list[str]) -> None:
    from .cost import Prices
    from .tenancy import usage_ops

    parser = argparse.ArgumentParser(prog="usage-report")
    parser.add_argument("--period")
    parser.add_argument("--org")
    parser.add_argument("--csv", action="store_true")
    args = parser.parse_args(argv)
    period = _period(args.period)
    async with open_services(Settings.from_env()) as services:
        rows = await usage_ops.report(services, period, args.org, Prices.from_env())
    if args.csv:
        out = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]) if rows else ["org_id"])
        out.writeheader()
        out.writerows(rows)
        return
    print(f"Usage for {period}. Costs are ESTIMATES (app/cost.py), for the operator only.")
    for title, group in (
        ("Organisations", [r for r in rows if not r["demo"]]),
        (
            "Public demo (a real spend, kept out of the totals above)",
            [r for r in rows if r["demo"]],
        ),
    ):
        print(f"\n{title}")
        print(
            f"{'org':<22} {'plan':<10} {'reports':>11} {'voice min':>9} {'storage MB':>10} "
            f"{'est. cost':>10} {'per report':>10} {'price':>8} {'margin':>7}"
        )
        for r in group:
            included = r["included"] if r["included"] is not None else "-"
            margin = "-" if r["margin"] is None else f"{r['margin']:.0%}"
            print(
                f"{r['org_id']:<22} {r['plan']:<10} {str(r['reports']) + '/' + str(included):>11} "
                f"{r['voice_minutes']:>9} {r['storage_mb']:>10} {_money(r['est_cost_usd']):>10} "
                f"{_money(r['cost_per_report_usd']):>10} {_money(r['price_usd']):>8} {margin:>7}"
            )
        sums = usage_ops.totals(group)
        print(
            f"{'total':<22} {'':<10} {sums['reports']:>11} {sums['voice_minutes']:>9} "
            f"{sums['storage_mb']:>10} {_money(sums['est_cost_usd']):>10}"
        )


async def usage_reconcile(argv: list[str]) -> None:
    from .cost import Prices, estimate
    from .tenancy import usage_ops

    parser = argparse.ArgumentParser(prog="usage-reconcile")
    parser.add_argument("--period")
    period = _period(parser.parse_args(argv).period)
    async with open_services(Settings.from_env()) as services:
        groups = await usage_ops.reconcile(services, period)
    print(
        f"Voice usage we recorded for {period}, to set beside https://platform.openai.com/usage for this"
    )
    print(
        "environment's OpenAI project. Tokens are what the pages reported; a gap above ~10% needs a look."
    )
    for name, g in groups.items():
        voice = estimate(
            {"voice_seconds": g["voice_seconds"], "voice_tokens": g["tokens"]}, Prices.from_env()
        )
        print(
            f"\n{name}: {g['voice_calls']} calls, {g['voice_seconds']} s ({g['voice_seconds'] / 60:.1f} min)"
        )
        for k, v in g["tokens"].items():
            print(f"  {k:<16} {v:>12,}")
        print(
            f"  est. realtime   {_money(voice['voice'])}   transcription {_money(voice['transcription'])}"
        )


async def usage_backfill(argv: list[str]) -> None:
    from .tenancy import usage_ops

    parser = argparse.ArgumentParser(prog="usage-backfill")
    parser.add_argument("--since", required=True)
    parser.add_argument("--org")
    args = parser.parse_args(argv)
    try:
        since = datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        sys.exit("--since must be YYYY-MM-DD")
    async with open_services(Settings.from_env()) as services:
        counts = await usage_ops.backfill(services, since, args.org)
    print(f"usage events written (already recorded ones are skipped): {counts or 'none'}")


async def usage_adjust(org_id: str, period: str, meter: str, delta: str, reason: str) -> None:
    from .tenancy import usage_ops

    if not delta.lstrip("-").isdigit():
        sys.exit("delta must be a whole number, e.g. -3")
    async with open_services(Settings.from_env()) as services:
        try:
            done = await usage_ops.adjust(services, org_id, period, meter, int(delta), reason)
        except ValueError as exc:
            sys.exit(f"usage-adjust: {exc}")
    print(
        f"{org_id}: {meter} {int(delta):+d} for {period}"
        if done
        else f"{org_id}: no such organisation"
    )


async def plan_set(org_id: str, plan_id: str) -> None:
    from .tenancy import usage_ops

    async with open_services(Settings.from_env()) as services:
        try:
            done = await usage_ops.set_plan(services, org_id, plan_id)
        except ValueError as exc:
            sys.exit(f"plan-set: {exc}")
    print(f"{org_id}: on the {plan_id} plan" if done else f"{org_id}: no such organisation")


async def plan_override(org_id: str, pair: str) -> None:
    from .tenancy import usage_ops

    key, sep, value = pair.partition("=")
    if not sep:
        sys.exit("plan-override needs key=value")
    async with open_services(Settings.from_env()) as services:
        try:
            done = await usage_ops.set_override(services, org_id, key.strip(), value.strip())
        except ValueError as exc:
            sys.exit(f"plan-override: {exc}")
    print(f"{org_id}: {key}={value}" if done else f"{org_id}: no such organisation")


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
    elif args[:1] == ["usage-report"]:
        asyncio.run(usage_report(args[1:]))
    elif args[:1] == ["usage-reconcile"]:
        asyncio.run(usage_reconcile(args[1:]))
    elif args[:1] == ["usage-backfill"]:
        asyncio.run(usage_backfill(args[1:]))
    elif len(args) >= 6 and args[0] == "usage-adjust":
        asyncio.run(usage_adjust(args[1], args[2], args[3], args[4], " ".join(args[5:])))
    elif len(args) == 3 and args[0] == "plan-set":
        asyncio.run(plan_set(args[1], args[2]))
    elif len(args) == 3 and args[0] == "plan-override":
        asyncio.run(plan_override(args[1], args[2]))
    else:
        sys.exit(__doc__)
