"""A project's integrations (Linear, GitHub, webhooks) and its delivery log. Logic: app/integrations/manage.py."""

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request, Response

from ..integrations import manage
from ..state import ServicesDep
from ..tenancy.errors import Invalid, NotFound, Unauthenticated
from .dashboard import ActorDep, Admin, Body, Viewer, _no_store


def _http(request: Request) -> httpx.AsyncClient:
    return request.app.state.ticket_http


Http = Annotated[httpx.AsyncClient, Depends(_http)]

router = APIRouter(
    prefix="/api/v1/orgs/{org_id}/projects/{project_id}/integrations",
    dependencies=[Depends(_no_store)],
)
public = APIRouter(prefix="/api/v1/integrations", dependencies=[Depends(_no_store)])


@router.get("")
async def overview(services: ServicesDep, access: Viewer, project_id: str) -> dict[str, Any]:
    return await manage.overview(services, access, project_id)


@router.get("/deliveries")
async def deliveries(
    request: Request, services: ServicesDep, access: Viewer, project_id: str
) -> dict[str, Any]:
    return await manage.deliveries(services, access, project_id, request.query_params)


@router.post("/deliveries/{delivery_id}/retry")
async def retry_delivery(
    services: ServicesDep, actor: ActorDep, access: Admin, project_id: str, delivery_id: str
) -> dict[str, Any]:
    return await manage.retry_delivery(services, actor, access, project_id, delivery_id)


@router.post("/{provider}/oauth")
async def start_oauth(
    services: ServicesDep, actor: ActorDep, access: Admin, project_id: str, provider: str
) -> dict[str, str]:
    if provider not in ("linear", "github"):
        raise NotFound()
    return await manage.start_oauth(services, actor, access, project_id, provider)


@router.post("/linear/api-key", status_code=201)
async def linear_key(
    services: ServicesDep, actor: ActorDep, access: Admin, project_id: str, body: Body, http: Http
) -> dict[str, Any]:
    return await manage.connect_linear_key(services, actor, access, project_id, body, http)


@router.post("/github/pat", status_code=201)
async def github_pat(
    services: ServicesDep, actor: ActorDep, access: Admin, project_id: str, body: Body, http: Http
) -> dict[str, Any]:
    return await manage.connect_github_pat(services, actor, access, project_id, body, http)


@router.post("/webhook", status_code=201)
async def webhook(
    services: ServicesDep, actor: ActorDep, access: Admin, project_id: str, body: Body
) -> dict[str, Any]:
    return await manage.create_webhook(services, actor, access, project_id, body)


@router.patch("/{destination_id}")
async def update(
    services: ServicesDep,
    actor: ActorDep,
    access: Admin,
    project_id: str,
    destination_id: str,
    body: Body,
) -> dict[str, Any]:
    return await manage.update(services, actor, access, project_id, destination_id, body)


@router.get("/{destination_id}/options")
async def options(
    request: Request,
    services: ServicesDep,
    access: Admin,
    project_id: str,
    destination_id: str,
    http: Http,
) -> dict[str, Any]:
    return await manage.options(
        services, access, project_id, destination_id, request.query_params, http
    )


@router.post("/{destination_id}/test")
async def test(
    services: ServicesDep,
    actor: ActorDep,
    access: Admin,
    project_id: str,
    destination_id: str,
    http: Http,
) -> dict[str, Any]:
    return await manage.test(services, actor, access, project_id, destination_id, http)


@router.post("/{destination_id}/rotate-secret")
async def rotate(
    services: ServicesDep, actor: ActorDep, access: Admin, project_id: str, destination_id: str
) -> dict[str, Any]:
    return await manage.rotate_secret(services, actor, access, project_id, destination_id)


@router.delete("/{destination_id}", status_code=204)
async def remove(
    services: ServicesDep,
    actor: ActorDep,
    access: Admin,
    project_id: str,
    destination_id: str,
    http: Http,
) -> Response:
    await manage.remove(services, actor, access, project_id, destination_id, http)
    return Response(status_code=204)


@public.post("/oauth/complete")
async def complete(
    services: ServicesDep, actor: ActorDep, body: Body, http: Http
) -> dict[str, str]:
    """The dashboard's callback page forwards the provider's redirect here, with the user's session."""
    return await manage.complete_oauth(services, actor, body, http)


@public.post("/github/webhook", status_code=204)
async def github_webhook(request: Request, services: ServicesDep) -> Response:
    body = await request.body()
    if len(body) > 1_000_000:
        raise Invalid()
    secret = services.settings.github_app_webhook_secret
    if not manage.github_signature_ok(secret, body, request.headers.get("x-hub-signature-256")):
        raise Unauthenticated()
    await manage.github_event(services, request.headers.get("x-github-event"), body)
    return Response(status_code=204)
