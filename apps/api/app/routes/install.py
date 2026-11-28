"""
Installing the widget: the snippet to paste, and the check that a page really has it. The two are what an agent
needs after creating a project, and are in the machine API so a person's copy-paste is not the only way in.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request

from .. import api_docs as docs
from .. import verify_install
from ..api_models import InstallSnippet, InstallVerification, VerifyInstallBody
from ..integrations.ssrf import Answer, safe_get
from ..public_urls import public_urls
from ..state import ServicesDep
from ..tenancy import install, projects
from ..tenancy.errors import Invalid
from .deps import ProjectsRead, body_up_to, no_store

# A page's HTML is far over the usual 16 KiB body, so this one route reads more (an escaped 1 MB page fits).
VERIFY_BODY_BYTES = 1_500_000

router = APIRouter(
    prefix="/api/v1/orgs/{org_id}/projects/{project_id}", dependencies=[Depends(no_store)]
)


@router.get(
    "/install",
    **docs.op(
        "getInstallSnippet",
        "Get the code that installs the widget",
        tag=docs.PROJECTS,
        ok=InstallSnippet,
        description="The exact script tag (`html`), the Next.js layout (`nextjs`) and the React component "
        "(`react`), with one of the project's active keys in them, plus the parts to write yourself: "
        "`loaderUrl`, `apiUrl` and `publicKey`. Put the page's origin in the project's allowed origins "
        "too, or the widget is refused.",
    ),
)
async def get_install(
    project_id: str,
    request: Request,
    access: ProjectsRead,
    services: ServicesDep,
    framework: Annotated[
        Literal["html", "next-app", "react"],
        Query(
            description="Which snippet is `snippet` in the answer. All three are always returned."
        ),
    ] = "html",
    key: Annotated[
        str | None,
        Query(
            description="The id (`key_...`) of the SDK key to put in the snippet. Default: the "
            "project's oldest active key."
        ),
    ] = None,
) -> dict[str, Any]:
    urls = public_urls(services.settings, request)
    return await install.install_view(services, access, project_id, urls, framework, key)


async def page_fetcher(request: Request, services: ServicesDep) -> verify_install.Fetch:
    """How a page is read: through the SSRF guard. A test replaces this dependency with a fake."""
    client, production = request.app.state.ticket_http, services.settings.is_production

    async def fetch(url: str) -> tuple[str, Answer]:
        return await safe_get(
            client, url, production=production, max_bytes=verify_install.MAX_PAGE_BYTES
        )

    return fetch


@router.post(
    "/verify",
    **docs.op(
        "verifyInstall",
        "Check that a page has the widget installed correctly",
        tag=docs.PROJECTS,
        ok=InstallVerification,
        body=VerifyInstallBody,
        description="Looks for the widget's script on the page and checks that its key is an active key of "
        "this project, that its `data-api` is this API, that the page's origin is allowed and that the "
        "loader is served. Every check that fails says how to fix it. The server fetches `url` itself "
        "(public addresses only); for `localhost` or a page behind a login, fetch it yourself and send "
        "its HTML as `html`. Changes nothing.",
    ),
)
async def verify(
    project_id: str,
    request: Request,
    access: ProjectsRead,
    services: ServicesDep,
    fetch: Annotated[verify_install.Fetch, Depends(page_fetcher)],
    body: Annotated[dict[str, Any], body_up_to(VERIFY_BODY_BYTES)],
) -> dict[str, Any]:
    url, html = body.get("url"), body.get("html")
    if not isinstance(url, str):
        raise Invalid("invalid_url", field="url")
    if html is not None and not isinstance(html, str):
        raise Invalid("invalid", field="html")
    project = await projects.get_project(services, access, project_id)
    urls = public_urls(services.settings, request)
    return await verify_install.verify(project=project, urls=urls, url=url, html=html, fetch=fetch)
