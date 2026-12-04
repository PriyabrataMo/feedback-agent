"""
Control-plane routes: everything the dashboard calls, always through the Next.js server and with a signed-in
user's bearer token, and the same routes for an agent holding an API token (docs/tenancy.md, "Dashboard";
docs/platform-plan.md). A route says what it needs in its `access` parameter (routes/deps.py).

The routes are thin on purpose. Each one authenticates, proves the caller's role in the org the URL
names, and hands over to app/tenancy, which owns the rules. Nothing here builds a scope or a query.
Sign-in and invite acceptance are browser flows and stay out of the machine API's documentation.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from .. import api_docs as docs
from ..api_models import (
    AddOriginBody,
    AuditEvents,
    ChangeRoleBody,
    CreatedInvite,
    CreateInviteBody,
    CreateKeyBody,
    CreateOrgBody,
    CreateProjectBody,
    InstallSnippet,
    Invites,
    Me,
    Members,
    Org,
    Origins,
    ProjectKey,
    ProjectKeys,
    Projects,
    ProjectWithKeys,
    RenameOrgBody,
    RoleChanged,
    UpdateProjectBody,
)
from ..state import ServicesDep
from ..tenancy import accounts, audit, lifecycle, orgs, projects
from ..tenancy.errors import Conflict
from .deps import (
    ActorDep,
    AuditPage,
    AuditRead,
    Body,
    IdemDep,
    InviteLinkAdmin,
    InvitesRead,
    KeysRead,
    KeysWrite,
    MemberLeave,
    MembersRead,
    MembersWrite,
    OrgAdmin,
    OrgOwner,
    OrgRead,
    OrgWrite,
    ProjectsRead,
    ProjectsWrite,
    SessionActorDep,
    no_store,
)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(no_store)])


# --- sign-in (browser flows) ------------------------------------------------------------------------


@router.post("/auth/google", include_in_schema=False)
async def sign_in_google(body: Body, services: ServicesDep) -> dict[str, Any]:
    token, user = await accounts.sign_in_google(services, body.get("id_token"), body.get("nonce"))
    return {"token": token, "user": user}


@router.post("/auth/dev", include_in_schema=False)
async def sign_in_dev(body: Body, services: ServicesDep) -> dict[str, Any]:
    token, user = await accounts.sign_in_dev(services, body.get("email"), body.get("name"))
    return {"token": token, "user": user}


@router.post("/auth/demo", include_in_schema=False)
async def sign_in_demo(request: Request, body: Body, services: ServicesDep) -> dict[str, Any]:
    client = request.client.host if request.client else ""
    token, user = await accounts.sign_in_demo(
        services, body.get("email"), body.get("password"), client
    )
    return {"token": token, "user": user}


@router.get("/auth/methods", include_in_schema=False)
async def auth_methods(services: ServicesDep) -> dict[str, bool]:
    return {
        "google": services.google is not None,
        "demo": services.settings.demo_login_enabled,
        "dev": not services.settings.is_production,
    }


@router.post("/auth/logout", status_code=204, include_in_schema=False)
async def sign_out(actor: SessionActorDep, services: ServicesDep) -> None:
    await accounts.sign_out(services, actor)


# --- who you are ------------------------------------------------------------------------------------


@router.get(
    "/me",
    **docs.op(
        "getMe",
        "Show who the credential is",
        tag=docs.ACCOUNT,
        ok=Me,
        description="With an API token, `orgs` lists only the token's organisation and `token` describes "
        "the token (its scopes and expiry). Use it to check a token works. Also says where Showbug lives "
        "(`apiUrl`, `loaderUrl`, `dashboardUrl`, `docsUrl`), which is what a tool that installs the widget "
        "writes into a page.",
    ),
)
async def me(request: Request, actor: ActorDep, services: ServicesDep) -> dict[str, Any]:
    web = services.settings.dashboard_base_url.rstrip("/")
    return {
        **await accounts.me(services, actor),
        "apiUrl": str(request.base_url).rstrip("/"),
        "loaderUrl": f"{web}/sdk/loader.js",
        "dashboardUrl": web,
        "docsUrl": f"{web}/docs",
    }


# --- organisations ----------------------------------------------------------------------------------


@router.post(
    "/orgs",
    **docs.op(
        "createOrg",
        "Create an organisation",
        tag=docs.ORGANISATION,
        status=201,
        ok=Org,
        body=CreateOrgBody,
        description="The caller becomes its first owner. Needs a signed-in user: an API token belongs to "
        "one organisation and cannot make another.",
    ),
)
async def create_org(body: Body, actor: SessionActorDep, services: ServicesDep) -> dict[str, Any]:
    return await orgs.create_org(services, actor, body.get("name"))


@router.get(
    "/orgs/{org_id}",
    **docs.op("getOrg", "Get the organisation", tag=docs.ORGANISATION, ok=Org),
)
async def get_org(access: OrgRead) -> dict[str, Any]:
    return orgs.org_view(access.org, access.role)


@router.patch(
    "/orgs/{org_id}",
    **docs.op(
        "renameOrg", "Rename the organisation", tag=docs.ORGANISATION, ok=Org, body=RenameOrgBody
    ),
)
async def rename_org(
    body: Body, access: OrgWrite, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.rename_org(services, actor, access, body.get("name"))


# Not in the machine API's document: the dashboard's settings page, for signed-in people only.


@router.get("/orgs/{org_id}/retention", include_in_schema=False)
async def get_retention(access: OrgAdmin) -> dict[str, Any]:
    return lifecycle.retention_view(access.org)


@router.put("/orgs/{org_id}/retention", include_in_schema=False)
async def set_retention(
    body: Body, access: OrgOwner, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    """Owner only, and only one of the choices (a longer retention is the operator's: app/cli.py set-retention)."""
    return await lifecycle.set_retention(services, actor, access, body.get("days"))


@router.delete("/orgs/{org_id}", status_code=202, include_in_schema=False)
async def delete_org(
    body: Body, access: OrgOwner, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    """Owner only. Marks the org deleting at once and purges it after a grace period (tenancy/lifecycle.py)."""
    return await lifecycle.request_deletion(services, actor, access, body.get("confirm"))


# --- members and invites ----------------------------------------------------------------------------


@router.get(
    "/orgs/{org_id}/members",
    **docs.op("listMembers", "List members", tag=docs.MEMBERS, ok=Members),
)
async def list_members(access: MembersRead, services: ServicesDep) -> dict[str, Any]:
    return {"members": await orgs.list_members(services, access)}


@router.patch(
    "/orgs/{org_id}/members/{user_id}",
    **docs.op(
        "changeMemberRole",
        "Change a member's role",
        tag=docs.MEMBERS,
        ok=RoleChanged,
        body=ChangeRoleBody,
        description="Admins manage non-owners; anything that touches an owner needs a signed-in owner. "
        "The last owner cannot be demoted.",
    ),
)
async def change_role(
    user_id: str, body: Body, access: MembersWrite, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.change_role(services, actor, access, user_id, body.get("role"))


@router.delete(
    "/orgs/{org_id}/members/{user_id}",
    **docs.op(
        "removeMember",
        "Remove a member",
        tag=docs.MEMBERS,
        status=204,
        destructive=True,
        description="Also revokes the API tokens that person made. Anyone may remove themselves "
        "(leave); removing someone else needs an admin. The last owner cannot be removed, and an API "
        "token cannot remove an owner, even the owner who made it.",
    ),
)
async def remove_member(
    user_id: str, access: MemberLeave, actor: ActorDep, services: ServicesDep
) -> None:
    await orgs.remove_member(services, actor, access, user_id)


@router.get(
    "/orgs/{org_id}/invites",
    **docs.op("listInvites", "List pending invites", tag=docs.INVITES, ok=Invites),
)
async def list_invites(access: InvitesRead, services: ServicesDep) -> dict[str, Any]:
    return {"invites": await orgs.list_invites(services, access)}


@router.post(
    "/orgs/{org_id}/invites",
    **docs.op(
        "createInvite",
        "Invite someone to the organisation",
        tag=docs.INVITES,
        status=201,
        ok=CreatedInvite,
        body=CreateInviteBody,
        description="The answer holds the invite link once; only its hash is stored. Inviting an address "
        "again replaces its earlier pending invite. An API token cannot invite an owner.",
    ),
)
async def create_invite(
    body: Body, access: MembersWrite, actor: ActorDep, services: ServicesDep, idem: IdemDep
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: orgs.create_invite(services, actor, access, body.get("email"), body.get("role")),
        redact=("token", "url"),
    )


@router.post(
    "/orgs/{org_id}/invites/{invite_id}/resend",
    **docs.op(
        "resendInvite",
        "Email an invite again",
        tag=docs.INVITES,
        status=201,
        ok=CreatedInvite,
        description="Makes a new invite for the same address and role, emails it, and ends the old link. "
        "At most one email per address a minute and five an hour (429 `rate_limited`).",
    ),
)
async def resend_invite(
    invite_id: str, access: MembersWrite, actor: ActorDep, services: ServicesDep, idem: IdemDep
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: orgs.resend_invite(services, actor, access, invite_id),
        redact=("token", "url"),
    )


# The dashboard's "Copy link" on an invite: a new link in place of the old one. Not part of the machine API.
@router.post("/orgs/{org_id}/invites/{invite_id}/link", status_code=201, include_in_schema=False)
async def renew_invite_link(
    invite_id: str, access: InviteLinkAdmin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.renew_invite_link(services, actor, access, invite_id)


@router.delete(
    "/orgs/{org_id}/invites/{invite_id}",
    **docs.op(
        "revokeInvite",
        "Revoke a pending invite",
        tag=docs.INVITES,
        status=204,
        destructive=True,
    ),
)
async def revoke_invite(
    invite_id: str, access: MembersWrite, actor: ActorDep, services: ServicesDep
) -> None:
    await orgs.revoke_invite(services, actor, access, invite_id)


@router.get("/invites/{token}", include_in_schema=False)
async def preview_invite(token: str, services: ServicesDep) -> dict[str, Any]:
    return await orgs.preview_invite(services, token)


@router.post("/invites/{token}/accept", include_in_schema=False)
async def accept_invite(
    token: str, actor: SessionActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await orgs.accept_invite(services, actor, token)


# --- audit ------------------------------------------------------------------------------------------


@router.get(
    "/orgs/{org_id}/audit",
    **docs.op(
        "listAuditEvents",
        "List the audit log",
        tag=docs.AUDIT,
        ok=AuditEvents,
        description="Newest first. `via` is set when an API token made the change.",
    ),
)
async def list_audit(access: AuditRead, services: ServicesDep, page: AuditPage) -> dict[str, Any]:
    events, cursor = await audit.list_events(services.mongo, access.scope, page=page)
    return {"events": events, "nextCursor": cursor}


# --- projects ---------------------------------------------------------------------------------------


@router.get(
    "/orgs/{org_id}/projects",
    **docs.op("listProjects", "List projects", tag=docs.PROJECTS, ok=Projects),
)
async def list_projects(access: ProjectsRead, services: ServicesDep) -> dict[str, Any]:
    return {"projects": await projects.list_projects(services, access)}


@router.post(
    "/orgs/{org_id}/projects",
    **docs.op(
        "createProject",
        "Create a project",
        tag=docs.PROJECTS,
        status=201,
        ok=ProjectWithKeys,
        body=CreateProjectBody,
        description="Also creates the project's first SDK key, labelled Default.",
    ),
)
async def create_project(
    body: Body, access: ProjectsWrite, actor: ActorDep, services: ServicesDep, idem: IdemDep
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: projects.create_project(
            services, actor, access, body.get("name"), body.get("allowedOrigins")
        ),
    )


@router.get(
    "/orgs/{org_id}/projects/{project_id}",
    **docs.op("getProject", "Get a project with its keys", tag=docs.PROJECTS, ok=ProjectWithKeys),
)
async def get_project(
    project_id: str, access: ProjectsRead, services: ServicesDep
) -> dict[str, Any]:
    return await projects.get_project(services, access, project_id)


@router.patch(
    "/orgs/{org_id}/projects/{project_id}",
    **docs.op(
        "updateProject",
        "Update a project",
        tag=docs.PROJECTS,
        ok=ProjectWithKeys,
        body=UpdateProjectBody,
        description="Send only the fields that change. `allowedOrigins` replaces the whole list: to "
        "add or remove one origin safely use the origins endpoints instead.",
    ),
)
async def update_project(
    project_id: str, body: Body, access: ProjectsWrite, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await projects.update_project(services, actor, access, project_id, body)


# --- allowed origins --------------------------------------------------------------------------------


@router.get(
    "/orgs/{org_id}/projects/{project_id}/origins",
    **docs.op(
        "listAllowedOrigins", "List a project's allowed origins", tag=docs.ORIGINS, ok=Origins
    ),
)
async def list_origins(
    project_id: str, access: ProjectsRead, services: ServicesDep
) -> dict[str, Any]:
    return {"origins": await projects.list_origins(services, access, project_id)}


@router.post(
    "/orgs/{org_id}/projects/{project_id}/origins",
    **docs.op(
        "addAllowedOrigin",
        "Allow a page's origin to use the project's keys",
        tag=docs.ORIGINS,
        ok=Origins,
        body=AddOriginBody,
        description="An origin is `scheme://host[:port]` with no path. Adding one the project already "
        "has changes nothing. Safe to run concurrently with other adds.",
    ),
)
async def add_origin(
    project_id: str, body: Body, access: ProjectsWrite, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    origins = await projects.add_origin(services, actor, access, project_id, body.get("origin"))
    return {"origins": origins}


@router.delete(
    "/orgs/{org_id}/projects/{project_id}/origins",
    **docs.op(
        "removeAllowedOrigin",
        "Stop allowing a page's origin",
        tag=docs.ORIGINS,
        ok=Origins,
        destructive=True,
        description="Pages on that origin stop being accepted at once. Removing one the project does "
        "not have changes nothing.",
    ),
)
async def remove_origin(
    project_id: str,
    access: ProjectsWrite,
    actor: ActorDep,
    services: ServicesDep,
    origin: Annotated[
        str,
        Query(
            description="The origin to remove, URL-encoded.", examples=["https://app.example.com"]
        ),
    ],
) -> dict[str, Any]:
    origins = await projects.remove_origin(services, actor, access, project_id, origin)
    return {"origins": origins}


# --- SDK keys ---------------------------------------------------------------------------------------


@router.get(
    "/orgs/{org_id}/projects/{project_id}/keys",
    **docs.op("listProjectKeys", "List a project's SDK keys", tag=docs.KEYS, ok=ProjectKeys),
)
async def list_keys(project_id: str, access: KeysRead, services: ServicesDep) -> dict[str, Any]:
    return {"keys": await projects.list_keys(services, access, project_id)}


@router.get(
    "/orgs/{org_id}/projects/{project_id}/install",
    **docs.op(
        "getInstallSnippet",
        "Get the script tag that installs the widget",
        tag=docs.KEYS,
        ok=InstallSnippet,
        description="The tag, with the project's newest active key, for a plain page (`html`) and for a "
        "Next.js layout (`nextApp`). The page's origin must also be allowed (addAllowedOrigin). "
        "`409 no_active_key` when the project has none.",
    ),
)
async def install_snippet(
    request: Request, project_id: str, access: KeysRead, services: ServicesDep
) -> dict[str, Any]:
    live = [
        k for k in await projects.list_keys(services, access, project_id) if k["status"] == "active"
    ]
    if not live:
        raise Conflict("no_active_key")
    key = live[-1]  # listed oldest first
    loader = f"{services.settings.dashboard_base_url.rstrip('/')}/sdk/loader.js"
    api = str(request.base_url).rstrip("/")
    attrs = f'src="{loader}" data-key="{key["publicKey"]}" data-api="{api}"'
    return {
        "projectId": project_id,
        "keyId": key["id"],
        "publicKey": key["publicKey"],
        "loaderUrl": loader,
        "apiUrl": api,
        "html": f"<script {attrs} async></script>",
        "nextApp": f'<Script {attrs} strategy="afterInteractive" />',
    }


@router.post(
    "/orgs/{org_id}/projects/{project_id}/keys",
    **docs.op(
        "createProjectKey",
        "Create an SDK key",
        tag=docs.KEYS,
        status=201,
        ok=ProjectKey,
        body=CreateKeyBody,
        description="A key (`pk_...`) goes in the widget's script tag. A project can hold ten active "
        "keys, so a key can be rotated without downtime.",
    ),
)
async def create_key(
    project_id: str,
    body: Body,
    access: KeysWrite,
    actor: ActorDep,
    services: ServicesDep,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: projects.create_key(services, actor, access, project_id, body.get("label")),
    )


@router.delete(
    "/orgs/{org_id}/projects/{project_id}/keys/{key_id}",
    **docs.op(
        "revokeProjectKey",
        "Revoke an SDK key",
        tag=docs.KEYS,
        ok=ProjectKey,
        destructive=True,
        description="Stops the key within 30 seconds: widgets that still use it can no longer record "
        "once each server's short-lived key cache lets it go. Revoking a key that is already revoked "
        "changes nothing.",
    ),
)
async def revoke_key(
    project_id: str, key_id: str, access: KeysWrite, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await projects.revoke_key(services, actor, access, project_id, key_id)
