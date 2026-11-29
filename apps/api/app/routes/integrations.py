"""
An organisation's connections to Linear and GitHub (logic: app/integrations/connections.py) and a project's
destinations and delivery log (app/integrations/manage.py).
"""

from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response

from .. import api_docs as docs
from ..api_models import (
    ConnectGithubBody,
    Connection,
    Connections,
    ConnectLinearBody,
    CreateIntegrationBody,
    CreateSlackBody,
    CreateWebhookBody,
    Deliveries,
    Delivery,
    Destination,
    IntegrationOptions,
    Integrations,
    OAuthStart,
    SlackCreated,
    StartConnectionBody,
    TestIssueResult,
    TestResult,
    UpdateIntegrationBody,
    WebhookSecret,
)
from ..integrations import connections as links
from ..integrations import manage
from ..state import ServicesDep
from ..tenancy.errors import NotFound, Unauthenticated
from .deps import (
    ActorDep,
    Body,
    DeliveriesPage,
    IdemDep,
    IntegrationsLookup,
    IntegrationsRead,
    IntegrationsWrite,
    SessionActorDep,
    capped_body,
    no_store,
)


def _http(request: Request) -> httpx.AsyncClient:
    return request.app.state.ticket_http


Http = Annotated[httpx.AsyncClient, Depends(_http)]

router = APIRouter(
    prefix="/api/v1/orgs/{org_id}/projects/{project_id}/integrations",
    dependencies=[Depends(no_store)],
)
connections = APIRouter(
    prefix="/api/v1/orgs/{org_id}/connections", dependencies=[Depends(no_store)]
)
public = APIRouter(prefix="/api/v1/integrations", dependencies=[Depends(no_store)])
MAX_WEBHOOK_BYTES = 1_000_000


@router.get(
    "",
    **docs.op(
        "listIntegrations",
        "List a project's integrations",
        tag=docs.INTEGRATIONS,
        ok=Integrations,
        description="A project's destinations: each Linear or GitHub one with the connection it sends "
        "through, and each webhook. Also says which connection methods this server offers (`providers`). "
        "Secrets are never returned.",
    ),
)
async def overview(
    services: ServicesDep, access: IntegrationsRead, project_id: str
) -> dict[str, Any]:
    return await manage.overview(services, access, project_id)


@router.get(
    "/deliveries",
    **docs.op(
        "listDeliveries",
        "List the delivery log",
        tag=docs.DELIVERIES,
        ok=Deliveries,
        description="What was sent to integrations, newest first. A `dead` delivery ran out of attempts "
        "and can be retried.",
    ),
)
async def deliveries(
    services: ServicesDep,
    access: IntegrationsRead,
    project_id: str,
    page: DeliveriesPage,
    status: Annotated[
        Literal["pending", "running", "succeeded", "dead", "cancelled"] | None,
        Query(description="Only deliveries in this state."),
    ] = None,
    destination: Annotated[str | None, Query(description="Only this integration's.")] = None,
    session: Annotated[str | None, Query(description="Only this session's.")] = None,
) -> dict[str, Any]:
    filters = {"status": status, "destination": destination, "session": session}
    return await manage.deliveries(
        services, access, project_id, {k: v for k, v in filters.items() if v}, page
    )


@router.post(
    "/deliveries/{delivery_id}/retry",
    **docs.op(
        "retryDelivery",
        "Retry a delivery",
        tag=docs.DELIVERIES,
        ok=Delivery,
        description="Makes a `dead` or `pending` delivery due now. A dead one gets its tries again; a "
        "pending one keeps the tries it has used.",
    ),
)
async def retry_delivery(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    delivery_id: str,
) -> dict[str, Any]:
    return await manage.retry_delivery(services, actor, access, project_id, delivery_id)


@router.post(
    "",
    **docs.op(
        "createIntegration",
        "Send a project's reports to Linear or GitHub",
        tag=docs.INTEGRATIONS,
        status=201,
        ok=Destination,
        body=CreateIntegrationBody,
        description="Creates a Linear or GitHub destination that sends through one of the org's connections "
        "(`listConnections`; connect one first if there is none). With the Linear team or the GitHub "
        "repository given it is active at once; without, it waits in `setup`. Pick them from "
        "`listConnectionOptions`.",
    ),
)
async def create_integration(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    body: Body,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access, lambda: manage.create_tracker(services, actor, access, project_id, body)
    )


@router.post(
    "/webhook",
    **docs.op(
        "createWebhook",
        "Create a webhook integration",
        tag=docs.INTEGRATIONS,
        status=201,
        ok=WebhookSecret,
        body=CreateWebhookBody,
        description="Showbug POSTs signed JSON events to `url`. The signing secret is in this answer "
        "once; a replay of the same request omits it, so store it before moving on.",
    ),
)
async def webhook(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    body: Body,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: manage.create_webhook(services, actor, access, project_id, body),
        redact=("secret",),
    )


@router.post(
    "/slack",
    **docs.op(
        "createSlackIntegration",
        "Post a project's reports to Slack",
        tag=docs.INTEGRATIONS,
        status=201,
        ok=SlackCreated,
        body=CreateSlackBody,
        description="Posts each finished report to a Slack channel through an incoming webhook (Slack, "
        "Apps, Incoming Webhooks). The URL is stored sealed and never returned. With `minSeverity: high` "
        "only reports rated high or critical are posted. Send a test message with `testIntegration`.",
    ),
)
async def slack(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    body: Body,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access, lambda: manage.create_slack(services, actor, access, project_id, body)
    )


@router.patch(
    "/{destination_id}",
    **docs.op(
        "updateIntegration",
        "Update an integration",
        tag=docs.INTEGRATIONS,
        ok=Destination,
        body=UpdateIntegrationBody,
        description="Send only what changes; which fields apply depends on the integration's `kind`. "
        "Setting a Linear team or a GitHub repository activates an integration that was in `setup`. "
        "A paused integration holds its reports and sends them when it is resumed.",
    ),
)
async def update(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    destination_id: str,
    body: Body,
) -> dict[str, Any]:
    return await manage.update(services, actor, access, project_id, destination_id, body)


@router.post(
    "/{destination_id}/test",
    **docs.op(
        "testIntegration",
        "Test an integration",
        tag=docs.INTEGRATIONS,
        ok=TestResult,
        description="A webhook gets a signed `ping`; Linear and GitHub are checked for reachability "
        "with the connection's credentials. The answer is kept on the integration (`health.lastTest`). "
        "A failure is reported in the answer, not as an HTTP error.",
    ),
)
async def test(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    destination_id: str,
    http: Http,
) -> dict[str, Any]:
    return await manage.test(services, actor, access, project_id, destination_id, http)


@router.post(
    "/{destination_id}/test-issue",
    **docs.op(
        "sendTestIssue",
        "Send a test issue",
        tag=docs.INTEGRATIONS,
        ok=TestIssueResult,
        description='Linear and GitHub only: opens a real issue titled "Showbug test issue" in the '
        "integration's team or repository, with its labels (and Linear project), then closes it (GitHub) or "
        "archives it (Linear). It is in the delivery log as a test, with its link. A failure is reported in "
        "the answer, not as an HTTP error.",
    ),
)
async def test_issue(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    destination_id: str,
    http: Http,
) -> dict[str, Any]:
    return await manage.test_issue(services, actor, access, project_id, destination_id, http)


@router.post(
    "/{destination_id}/rotate-secret",
    **docs.op(
        "rotateWebhookSecret",
        "Rotate a webhook's signing secret",
        tag=docs.INTEGRATIONS,
        ok=WebhookSecret,
        destructive=True,
        description="Returns the new secret once. The old one keeps signing (a second `v1=` value) for "
        "24 hours, then stops: update your receiver within that time.",
    ),
)
async def rotate(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    destination_id: str,
) -> dict[str, Any]:
    return await manage.rotate_secret(services, actor, access, project_id, destination_id)


@router.delete(
    "/{destination_id}",
    **docs.op(
        "removeIntegration",
        "Remove an integration",
        tag=docs.INTEGRATIONS,
        status=204,
        destructive=True,
        description="Deletes the integration and cancels its pending deliveries. Reports stop reaching "
        "that destination. The connection it sent through stays, for the org's other projects.",
    ),
)
async def remove(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    project_id: str,
    destination_id: str,
) -> Response:
    await manage.remove(services, actor, access, project_id, destination_id)
    return Response(status_code=204)


@connections.get(
    "",
    **docs.op(
        "listConnections",
        "List the organisation's connections",
        tag=docs.INTEGRATIONS,
        ok=Connections,
        description="The Linear workspaces and GitHub accounts connected once for the whole organisation, "
        "each with the projects whose integrations send through it, and which connection methods this "
        "server offers. Secrets are never returned: a connection shows who it is connected as.",
    ),
)
async def list_connections(services: ServicesDep, access: IntegrationsRead) -> dict[str, Any]:
    return await links.overview(services, access)


@connections.post(
    "/linear/api-key",
    **docs.op(
        "connectLinearApiKey",
        "Connect Linear with an API key",
        tag=docs.INTEGRATIONS,
        status=201,
        ok=Connection,
        body=ConnectLinearBody,
        description="The key is checked against Linear, then stored encrypted and never shown again. "
        "Then send a project's reports to a team with `createIntegration`.",
    ),
)
async def linear_key(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    body: Body,
    http: Http,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access, lambda: links.connect_linear_key(services, actor, access, body, http)
    )


@connections.post(
    "/github/pat",
    **docs.op(
        "connectGithubToken",
        "Connect GitHub with a personal access token",
        tag=docs.INTEGRATIONS,
        status=201,
        ok=Connection,
        body=ConnectGithubBody,
        description="The token is checked against GitHub, then stored encrypted and never shown again. "
        "Then send a project's reports to a repository with `createIntegration`.",
    ),
)
async def github_pat(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    body: Body,
    http: Http,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access, lambda: links.connect_github_pat(services, actor, access, body, http)
    )


@connections.post(
    "/{provider}/oauth",
    **docs.op(
        "startConnectionOAuth",
        "Start connecting Linear or GitHub in a browser",
        tag=docs.INTEGRATIONS,
        ok=OAuthStart,
        body=StartConnectionBody,
        description="Returns a URL a person opens to authorise Linear or install the GitHub App. The "
        "dashboard finishes the flow, so an agent can only hand the URL over. For a fully automatic setup "
        "use an API key or token instead.",
        mcp=False,
    ),
)
async def start_oauth(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    provider: str,
    body: Body,
) -> dict[str, str]:
    if provider not in links.KINDS:
        raise NotFound()
    return await links.start_oauth(services, actor, access, provider, body.get("projectId"))


@connections.get(
    "/{connection_id}/options",
    **docs.op(
        "listConnectionOptions",
        "List what a connection can target",
        tag=docs.INTEGRATIONS,
        ok=IntegrationOptions,
        description="Live from the provider: Linear teams, and with `?team=` that team's labels and "
        "projects; GitHub repositories the credentials can open issues in (up to 500, by name), or with "
        "`?repo=owner/name` only that repository's labels.",
    ),
)
async def connection_options(
    services: ServicesDep,
    access: IntegrationsLookup,
    connection_id: str,
    http: Http,
    team: Annotated[str | None, Query(description="Linear: the team whose labels to list.")] = None,
    repo: Annotated[
        str | None, Query(description="GitHub: `owner/name`, to list its labels.")
    ] = None,
) -> dict[str, Any]:
    picked = {k: v for k, v in (("team", team), ("repo", repo)) if v}
    return await links.options(services, access, connection_id, picked, http)


@connections.post(
    "/{connection_id}/test",
    **docs.op(
        "testConnection",
        "Test a connection",
        tag=docs.INTEGRATIONS,
        ok=TestResult,
        description="Checks the stored credentials with the provider and keeps the answer "
        "(`health.lastTest`). Credentials the provider refuses make the connection `error`; a passing "
        "test makes it `active` again. A failure is reported in the answer, not as an HTTP error.",
    ),
)
async def test_connection(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    connection_id: str,
    http: Http,
) -> dict[str, Any]:
    return await links.test(services, actor, access, connection_id, http)


@connections.delete(
    "/{connection_id}",
    **docs.op(
        "disconnectConnection",
        "Disconnect Linear or GitHub",
        tag=docs.INTEGRATIONS,
        status=204,
        destructive=True,
        description="Removes the connection and its stored credentials, and removes every project's "
        "integration that sends through it, cancelling what they had queued. Linear is told to revoke an "
        "OAuth grant; a key or a token is only forgotten here, so revoke it at the provider too. Issues "
        "already created stay where they are.",
    ),
)
async def disconnect(
    services: ServicesDep,
    actor: ActorDep,
    access: IntegrationsWrite,
    connection_id: str,
    http: Http,
) -> Response:
    await links.disconnect(services, actor, access, connection_id, http)
    return Response(status_code=204)


@public.post("/oauth/complete", include_in_schema=False)
async def complete(
    services: ServicesDep, actor: SessionActorDep, body: Body, http: Http
) -> dict[str, str | None]:
    """The dashboard's callback page forwards the provider's redirect here, with the user's session."""
    return await links.complete_oauth(services, actor, body, http)


@public.post("/github/webhook", status_code=204, include_in_schema=False)
async def github_webhook(request: Request, services: ServicesDep) -> Response:
    # Read with a cap, before the signature check: this endpoint is open to the internet.
    body = await capped_body(request, MAX_WEBHOOK_BYTES)
    secret = services.settings.github_app_webhook_secret
    if not links.github_signature_ok(secret, body, request.headers.get("x-hub-signature-256")):
        raise Unauthenticated()
    await links.github_event(services, request.headers.get("x-github-event"), body)
    return Response(status_code=204)
