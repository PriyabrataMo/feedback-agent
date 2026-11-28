"""
Control-plane routes: everything the dashboard calls, always through the Next.js server and always with
a signed-in user's bearer token (docs/tenancy.md, "Dashboard"; docs/platform-plan.md).

The routes are thin on purpose. Each one authenticates, proves the caller's role in the org the URL
names, and hands over to app/tenancy, which owns the rules. Nothing here builds a scope or a query.
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from ..state import ServicesDep
from ..tenancy import accounts, audit, orgs, projects
from ..tenancy.dashboard_auth import Actor, OrgAccess, Role, authenticate, org_access
from ..tenancy.errors import DomainError, Invalid

MAX_BODY_BYTES = 16_384


def _no_store(response: Response) -> None:
    # Every answer here is about one signed-in user; no cache may keep it.
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/v1", dependencies=[Depends(_no_store)])


async def _body(request: Request) -> dict[str, Any]:
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BODY_BYTES:
            raise DomainError("too_large", status=413)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as error:
        raise Invalid() from error
    if not isinstance(parsed, dict):
        raise Invalid()
    return parsed


Body = Annotated[dict[str, Any], Depends(_body)]


async def _actor(request: Request, services: ServicesDep) -> Actor:
    # The org in the URL, if any, is looked up together with the user (see `authenticate`).
    return await authenticate(
        services, request.headers.get("authorization"), request.path_params.get("org_id")
    )


ActorDep = Annotated[Actor, Depends(_actor)]


def _member(at_least: Role) -> Any:
    async def dependency(org_id: str, actor: ActorDep, services: ServicesDep) -> OrgAccess:
        return await org_access(services, actor, org_id, at_least)

    return Depends(dependency)


Viewer = Annotated[OrgAccess, _member("viewer")]
Admin = Annotated[OrgAccess, _member("admin")]


# --- sign-in ----------------------------------------------------------------------------------------


@router.post("/auth/google")
async def sign_in_google(body: Body, services: ServicesDep) -> dict[str, Any]:
    token, user = await accounts.sign_in_google(services, body.get("id_token"), body.get("nonce"))
    return {"token": token, "user": user}


@router.post("/auth/dev")
async def sign_in_dev(body: Body, services: ServicesDep) -> dict[str, Any]:
    token, user = await accounts.sign_in_dev(services, body.get("email"), body.get("name"))
    return {"token": token, "user": user}


@router.post("/auth/demo")
async def sign_in_demo(request: Request, body: Body, services: ServicesDep) -> dict[str, Any]:
    client = request.client.host if request.client else ""
    token, user = await accounts.sign_in_demo(
        services, body.get("email"), body.get("password"), client
    )
    return {"token": token, "user": user}


@router.get("/auth/methods")
async def auth_methods(services: ServicesDep) -> dict[str, bool]:
    return {
        "google": services.google is not None,
        "demo": services.settings.demo_login_enabled,
        "dev": not services.settings.is_production,
    }


@router.post("/auth/logout", status_code=204)
async def sign_out(actor: ActorDep, services: ServicesDep) -> None:
    await accounts.sign_out(services, actor)


@router.get("/me")
async def me(actor: ActorDep, services: ServicesDep) -> dict[str, Any]:
    return await accounts.me(services, actor)


# --- organisations ----------------------------------------------------------------------------------


@router.post("/orgs", status_code=201)
async def create_org(body: Body, actor: ActorDep, services: ServicesDep) -> dict[str, Any]:
    return await orgs.create_org(services, actor, body.get("name"))


@router.get("/orgs/{org_id}")
async def get_org(access: Viewer) -> dict[str, Any]:
    return orgs.org_view(access.org, access.role)


@router.patch("/orgs/{org_id}")
async def rename_org(
    body: Body, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.rename_org(services, actor, access, body.get("name"))


@router.get("/orgs/{org_id}/members")
async def list_members(access: Viewer, services: ServicesDep) -> dict[str, Any]:
    return {"members": await orgs.list_members(services, access)}


@router.patch("/orgs/{org_id}/members/{user_id}")
async def change_role(
    user_id: str, body: Body, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.change_role(services, actor, access, user_id, body.get("role"))


@router.delete("/orgs/{org_id}/members/{user_id}", status_code=204)
async def remove_member(
    user_id: str, access: Viewer, actor: ActorDep, services: ServicesDep
) -> None:
    # Viewer is enough to reach this: anyone may leave. Removing someone else is checked inside.
    await orgs.remove_member(services, actor, access, user_id)


@router.get("/orgs/{org_id}/invites")
async def list_invites(access: Admin, services: ServicesDep) -> dict[str, Any]:
    return {"invites": await orgs.list_invites(services, access)}


@router.post("/orgs/{org_id}/invites", status_code=201)
async def create_invite(
    body: Body, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.create_invite(services, actor, access, body.get("email"), body.get("role"))


@router.delete("/orgs/{org_id}/invites/{invite_id}", status_code=204)
async def revoke_invite(
    invite_id: str, access: Admin, actor: ActorDep, services: ServicesDep
) -> None:
    await orgs.revoke_invite(services, actor, access, invite_id)


@router.get("/invites/{token}")
async def preview_invite(token: str, services: ServicesDep) -> dict[str, Any]:
    return await orgs.preview_invite(services, token)


@router.post("/invites/{token}/accept")
async def accept_invite(token: str, actor: ActorDep, services: ServicesDep) -> dict[str, Any]:
    return await orgs.accept_invite(services, actor, token)


@router.get("/orgs/{org_id}/audit")
async def list_audit(access: Admin, services: ServicesDep) -> dict[str, Any]:
    return {"events": await audit.list_events(services.mongo, access.scope)}


# --- projects and keys ------------------------------------------------------------------------------


@router.get("/orgs/{org_id}/projects")
async def list_projects(access: Viewer, services: ServicesDep) -> dict[str, Any]:
    return {"projects": await projects.list_projects(services, access)}


@router.post("/orgs/{org_id}/projects", status_code=201)
async def create_project(
    body: Body, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await projects.create_project(
        services, actor, access, body.get("name"), body.get("allowedOrigins")
    )


@router.get("/orgs/{org_id}/projects/{project_id}")
async def get_project(project_id: str, access: Viewer, services: ServicesDep) -> dict[str, Any]:
    return await projects.get_project(services, access, project_id)


@router.patch("/orgs/{org_id}/projects/{project_id}")
async def update_project(
    project_id: str, body: Body, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await projects.update_project(services, actor, access, project_id, body)


@router.get("/orgs/{org_id}/projects/{project_id}/keys")
async def list_keys(project_id: str, access: Viewer, services: ServicesDep) -> dict[str, Any]:
    return {"keys": await projects.list_keys(services, access, project_id)}


@router.post("/orgs/{org_id}/projects/{project_id}/keys", status_code=201)
async def create_key(
    project_id: str, body: Body, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await projects.create_key(services, actor, access, project_id, body.get("label"))


@router.delete("/orgs/{org_id}/projects/{project_id}/keys/{key_id}")
async def revoke_key(
    project_id: str, key_id: str, access: Admin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await projects.revoke_key(services, actor, access, project_id, key_id)
