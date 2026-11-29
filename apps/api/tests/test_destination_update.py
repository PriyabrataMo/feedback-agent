"""
Changing a destination (app/integrations/manage.update) past what test_connections.py covers. A webhook's new
address goes through the same check as a new webhook's, so one made to post somewhere public cannot be pointed
inside the network afterwards, and what the dashboard shows as "Connected as" follows the address. A refused change
leaves the destination as it was and records nothing.
"""

import dataclasses
from typing import Any

import pytest
from tenancy_kit import World
from test_connections import _admin
from test_integrations import _destination, public

from app.integrations import manage
from app.integrations.ssrf import Resolver
from app.state import Services
from app.tenancy.errors import Invalid

OLD = "https://hooks.old.example/in"


async def private(_host: str, _port: int) -> list[str]:
    return ["10.0.0.5"]


async def partly_private(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34", "10.0.0.5"]


async def nowhere(_host: str, _port: int) -> list[str]:
    raise OSError("no such host")


@pytest.fixture
def production(services: Services) -> Services:
    """In production a webhook's host has to be public (in development it may be anywhere)."""
    settings = dataclasses.replace(services.settings, environment="production")
    assert settings.is_production
    return dataclasses.replace(services, settings=settings)


async def _webhook(services: Services, world: World) -> dict[str, Any]:
    actor, access = await _admin(services, world)
    body = {"url": OLD, "events": ["session.completed"]}
    made = await manage.create_webhook(
        services, actor, access, world.a.project_id, body, resolve=public
    )
    return made["destination"]


async def _update(
    services: Services,
    world: World,
    destination_id: str,
    patch: dict[str, Any],
    resolve: Resolver = public,
) -> dict[str, Any]:
    actor, access = await _admin(services, world)
    return await manage.update(
        services, actor, access, world.a.project_id, destination_id, patch, resolve=resolve
    )


async def _refused(
    services: Services,
    world: World,
    destination_id: str,
    patch: dict[str, Any],
    code: str,
    resolve: Resolver = public,
) -> None:
    """`patch` is refused with `code`, and the destination and the audit log are as they were."""
    before = await world.raw["destinations"].find_one({"_id": destination_id})
    logged = await world.raw["audit_events"].count_documents({})
    with pytest.raises(Invalid) as refused:
        await _update(services, world, destination_id, patch, resolve)
    assert refused.value.code == code
    assert await world.raw["destinations"].find_one({"_id": destination_id}) == before
    assert await world.raw["audit_events"].count_documents({}) == logged


@pytest.mark.parametrize(
    ("url", "resolve", "code"),
    [
        ("https://10.0.0.5/hook", public, "webhook_private_address"),
        ("https://127.0.0.1:8443/hook", public, "webhook_private_address"),
        ("https://169.254.169.254/latest/meta-data", public, "webhook_private_address"),
        ("https://[::1]/hook", public, "webhook_private_address"),
        ("https://[64:ff9b::a00:5]/hook", public, "webhook_private_address"),  # NAT64, 10.0.0.5
        ("https://hooks.internal.example/in", private, "webhook_private_address"),
        ("https://hooks.internal.example/in", partly_private, "webhook_private_address"),
        ("https://hooks.gone.example/in", nowhere, "webhook_unresolvable"),
        ("http://hooks.new.example/in", public, "webhook_https_required"),
        ("https://user:pass@hooks.new.example/in", public, "webhook_bad_url"),
        ("not an address", public, "webhook_bad_url"),
        (42, public, "webhook_bad_url"),
    ],
)
async def test_a_webhook_cannot_be_pointed_inside_the_network_after_it_was_made(
    production: Services, world: World, url: object, resolve: Resolver, code: str
) -> None:
    hook = await _webhook(production, world)
    await _refused(production, world, hook["id"], {"url": url}, code, resolve)


async def test_a_webhook_pointed_somewhere_else_says_where_it_now_sends(
    production: Services, world: World
) -> None:
    hook = await _webhook(production, world)
    assert hook["account"] == {"name": "hooks.old.example"}

    moved = await _update(production, world, hook["id"], {"url": "https://hooks.new.example/in"})
    assert moved["config"]["url"] == "https://hooks.new.example/in"
    # The dashboard shows this as "Connected as": it must not still name the old host.
    assert moved["account"] == {"name": "hooks.new.example"}
    stored = await world.raw["destinations"].find_one({"_id": hook["id"]})
    assert stored is not None
    assert stored["account"] == {"name": "hooks.new.example"}


async def test_a_webhook_listens_only_for_events_there_are(
    services: Services, world: World
) -> None:
    hook = await _webhook(services, world)
    changed = await _update(
        services, world, hook["id"], {"events": ["ticket.created", "ticket.created"]}
    )
    assert changed["config"]["events"] == ["ticket.created"]
    for events in ([], ["session.started"], "ticket.created", None):
        await _refused(services, world, hook["id"], {"events": events}, "invalid_events")


@pytest.mark.parametrize(
    ("kind", "patch"),
    [
        ("webhook", {}),
        ("webhook", {"teamId": "team-1"}),
        ("webhook", {"url": OLD, "secret": "chosen-by-the-caller"}),
        ("linear", {"url": "https://hooks.example/in"}),
        ("linear", {"repo": "acme/shop"}),
        ("github", {"teamId": "team-1"}),
        ("github", {"events": ["ticket.created"]}),
    ],
)
async def test_a_change_to_a_field_the_kind_does_not_have_is_refused(
    services: Services, world: World, kind: str, patch: dict[str, Any]
) -> None:
    dest = await _destination(services, world, kind, url=OLD, events=["session.completed"])
    await _refused(services, world, dest["_id"], patch, "invalid")


@pytest.mark.parametrize("status", ["deleting", "setup", "error", None, ["active"]])
async def test_a_destination_is_only_ever_set_active_or_paused(
    services: Services, world: World, status: object
) -> None:
    hook = await _webhook(services, world)
    await _refused(services, world, hook["id"], {"status": status}, "invalid_status")


async def test_a_tracker_with_nowhere_to_send_cannot_be_set_active(
    services: Services, world: World
) -> None:
    linear = await _destination(services, world, "linear")  # connected, no team picked yet
    await world.raw["destinations"].update_one(
        {"_id": linear["_id"]}, {"$set": {"status": "setup"}}
    )
    await _refused(services, world, linear["_id"], {"status": "active"}, "setup_incomplete")
    labelled = await _update(services, world, linear["_id"], {"labelIds": ["lbl-1"]})
    assert (labelled["status"], labelled["config"]["label_ids"]) == ("setup", ["lbl-1"])

    # A team is not enough without the connection it sends through.
    await world.raw["destinations"].update_one(
        {"_id": linear["_id"]}, {"$unset": {"connection_id": ""}}
    )
    await _refused(
        services, world, linear["_id"], {"teamId": "team-1", "status": "active"}, "setup_incomplete"
    )
    paused = await _update(services, world, linear["_id"], {"teamId": "team-1", "status": "paused"})
    assert (paused["status"], paused["config"]["team_id"]) == ("paused", "team-1")
