"""
The browser sign-in for machines, as a terminal and the dashboard's approval page call it (the rules and the design:
app/tenancy/device_login.py). Not in the machine API's OpenAPI document: it is a sign-in flow, like the invite and
OAuth ones, and an agent has no use for it as a tool.

The terminal's two routes take no credential (holding the device code is the proof). The approval page's three are
for a signed-in person, never an API token: an API token cannot approve the sign-in of another one.
"""

from typing import Any

from fastapi import APIRouter, Depends, Request

from ..state import ServicesDep
from ..tenancy import device_login
from .deps import Body, SessionActorDep, no_store

router = APIRouter(prefix="/api/v1/device", dependencies=[Depends(no_store)])


def _address(request: Request) -> str:
    # The caller's own address: uvicorn reads it from the proxy's X-Forwarded-For (FORWARDED_ALLOW_IPS).
    return request.client.host if request.client else ""


@router.post("/code", include_in_schema=False)
async def start(request: Request, body: Body, services: ServicesDep) -> dict[str, Any]:
    return await device_login.start(services, body, _address(request))


@router.post("/token", include_in_schema=False)
async def poll(request: Request, body: Body, services: ServicesDep) -> dict[str, Any]:
    return await device_login.poll(services, body, _address(request))


@router.get("/requests/{user_code}", include_in_schema=False)
async def describe(user_code: str, actor: SessionActorDep, services: ServicesDep) -> dict[str, Any]:
    return await device_login.describe(services, actor, user_code)


@router.post("/requests/{user_code}/approve", include_in_schema=False)
async def approve(
    user_code: str, body: Body, actor: SessionActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await device_login.approve(services, actor, user_code, body.get("orgId"))


@router.post("/requests/{user_code}/deny", include_in_schema=False)
async def deny(user_code: str, actor: SessionActorDep, services: ServicesDep) -> dict[str, Any]:
    return await device_login.deny(services, actor, user_code)
