"""
`verifyInstall`: does a page really have the widget, and will Showbug accept reports from it. The checks are plain
functions of the page's HTML and the project, so most of these tests give them a page and read the answer; the route
tests prove who may ask and that a page's size does not hit the usual body cap; the fetch tests prove the SSRF
guard (the same one a webhook URL gets) holds for a page address too.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from fastapi import FastAPI
from tenancy_kit import World, add_member

from app import verify_install
from app.integrations.ssrf import Answer, UnsafeUrl, safe_get
from app.public_urls import PublicUrls
from app.routes import install as install_routes
from app.state import Services
from app.tenancy.errors import Invalid

WEB, API = "https://web.example", "https://api.example"
URLS = PublicUrls(api=API, web=WEB)
PAGE = "https://app.example.com/"


def project(*, origins: tuple[str, ...] = ("https://app.example.com",)) -> dict[str, Any]:
    return {
        "id": "prj_one",
        "allowedOrigins": list(origins),
        "keys": [
            {"id": "key_a", "publicKey": "pk_active_key", "status": "active"},
            {"id": "key_r", "publicKey": "pk_revoked_key", "status": "revoked"},
        ],
    }


def tag(*, key: str | None = "pk_active_key", api: str | None = API) -> str:
    attrs = f' data-key="{key}"' if key else ""
    attrs += f' data-api="{api}"' if api else ""
    return f'<html><body><script src="{WEB}/sdk/loader.js"{attrs} async></script></body></html>'


def served(page: str = "", *, loader_status: int = 200) -> verify_install.Fetch:
    """A fetch that serves `page` at the page's address and the loader at the loader's."""

    async def fetch(url: str) -> tuple[str, Answer]:
        if url == f"{WEB}/sdk/loader.js":
            return url, Answer(loader_status, httpx.Headers(), b"/* showbug loader */")
        return url, Answer(200, httpx.Headers(), page.encode())

    return fetch


async def check(html: str | None = None, *, url: str = PAGE, fetch=None, **kw) -> dict[str, Any]:
    return await verify_install.verify(
        project=kw.get("project") or project(),
        urls=URLS,
        url=url,
        html=html,
        fetch=fetch or served(),
    )


def by_name(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    assert [c["check"] for c in answer["checks"]] == [
        "page",
        "tag",
        "key",
        "api",
        "origin",
        "loader",
    ]
    return {c["check"]: c for c in answer["checks"]}


async def test_a_page_that_is_installed_correctly_passes_every_check():
    answer = await check(tag())
    assert answer["ok"] is True and answer["origin"] == "https://app.example.com"
    assert all(c["ok"] and c["fix"] is None for c in answer["checks"])
    assert by_name(answer)["tag"]["detail"] == f"{WEB}/sdk/loader.js"


async def test_the_page_can_be_fetched_by_the_server_instead():
    answer = await check(None, fetch=served(tag()))
    assert answer["ok"] is True and by_name(answer)["page"]["detail"] == "HTTP 200"


async def test_the_inline_form_next_js_renders_for_next_script_is_found():
    inline = (
        '<html><script>(self.__next_s=self.__next_s||[]).push(["' + WEB + '/sdk/loader.js",'
        '{"data-key":"pk_active_key","data-api":"'
        + API
        + '","strategy":"afterInteractive"}])</script></html>'
    )
    answer = await check(inline)
    assert answer["ok"] is True


async def test_no_tag_says_what_to_add_and_that_javascript_added_tags_cannot_be_seen():
    answer = await check("<html><body>hello</body></html>")
    checks = by_name(answer)
    assert answer["ok"] is False and not checks["tag"]["ok"]
    assert "get_install_snippet" in checks["tag"]["fix"] and "prj_one" in checks["tag"]["fix"]
    assert "JavaScript" in checks["tag"]["fix"]
    assert not checks["key"]["ok"] and not checks["api"]["ok"]
    assert (
        checks["origin"]["ok"] and checks["loader"]["ok"]
    )  # these do not depend on the page's code


async def test_a_key_that_is_revoked_or_not_this_projects_is_refused_with_the_keys_to_use():
    revoked = by_name(await check(tag(key="pk_revoked_key")))["key"]
    assert not revoked["ok"] and revoked["detail"] == "This key is revoked."
    assert "pk_active_key" in revoked["fix"] and "pk_revoked_key" not in revoked["fix"]
    other = by_name(await check(tag(key="pk_somebody_elses")))["key"]
    assert not other["ok"] and "not one of this project's" in other["detail"]
    none = by_name(await check(tag(key=None)))["key"]
    assert not none["ok"] and "data-key" in none["fix"]


async def test_a_missing_or_wrong_data_api_is_named_with_the_one_to_use():
    missing = by_name(await check(tag(api=None)))["api"]
    assert not missing["ok"] and f'data-api="{API}"' in missing["fix"]
    assert (
        "web host" in missing["detail"]
    )  # the loader would call the page's own host, which has no API
    wrong = by_name(await check(tag(api="https://elsewhere.example")))["api"]
    assert not wrong["ok"] and "https://elsewhere.example" in wrong["detail"]
    assert by_name(await check(tag(api=API + "/")))["api"]["ok"]  # a trailing slash is the same API


async def test_an_origin_that_is_not_allowed_says_how_to_allow_it():
    answer = await check(tag(), project=project(origins=("https://other.example",)))
    origin = by_name(answer)["origin"]
    assert answer["ok"] is False and not origin["ok"]
    assert "add_allowed_origin" in origin["fix"] and "https://app.example.com" in origin["fix"]
    assert "showbug origins add prj_one https://app.example.com" in origin["fix"]
    # A path, a query and a default port do not change the origin that is checked.
    assert (await check(tag(), url="https://app.example.com:443/a/b?x=1#y"))["origin"] == (
        "https://app.example.com"
    )
    local = await check(
        tag(), url="http://localhost:3000/", project=project(origins=("http://localhost:3000",))
    )
    assert local["ok"] is True


async def test_a_loader_that_is_not_served_is_reported():
    answer = await check(tag(), fetch=served(loader_status=404))
    loader = by_name(answer)["loader"]
    assert answer["ok"] is False and not loader["ok"] and loader["detail"] == "HTTP 404"
    assert WEB in loader["fix"]


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        ("private_address", "private or internal"),
        ("https_required", "Only https"),
        ("unresolvable", "does not resolve"),
        ("bad_url", "not a page address"),
    ],
)
async def test_a_page_the_server_will_not_fetch_says_why_and_the_rest_is_not_checked(
    reason: str, said: str
):
    async def refuse(url: str) -> tuple[str, Answer]:
        if url.startswith(WEB):
            return url, Answer(200, httpx.Headers(), b"showbug")
        raise UnsafeUrl(reason)

    checks = by_name(await check(None, fetch=refuse))
    assert not checks["page"]["ok"] and said in checks["page"]["detail"]
    assert "html" in checks["page"]["fix"]  # the way out: send the page yourself
    for name in ("tag", "key", "api"):
        assert not checks[name]["ok"] and checks[name]["detail"].startswith("Not checked")
        assert checks[name]["fix"] is None
    assert checks["origin"]["ok"]


async def test_a_page_that_errors_or_does_not_answer_is_not_ok():
    answer = await check(None, fetch=lambda url: _answer(url, 503))
    assert by_name(answer)["page"]["detail"] == "HTTP 503" and not answer["ok"]

    async def hang(url: str) -> tuple[str, Answer]:
        raise httpx.ConnectTimeout("slow")

    assert by_name(await check(None, fetch=hang))["page"]["detail"] == "The page did not answer."


def _answer(url: str, status: int) -> Awaitable[tuple[str, Answer]]:
    async def make() -> tuple[str, Answer]:
        if url.startswith(WEB):
            return url, Answer(200, httpx.Headers(), b"showbug")
        return url, Answer(status, httpx.Headers(), b"")

    return make()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a url",
        "ftp://app.example.com/",
        "https://",
        "https://user:pw@app.example.com/",
        "//x",
        "x",
    ],
)
async def test_an_address_that_is_not_a_page_is_refused(url: str):
    with pytest.raises(Invalid) as refused:
        await check(tag(), url=url)
    assert refused.value.code == "invalid_url" and refused.value.field == "url"


# --- the route ------------------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def app(services: Services) -> FastAPI:
    return make_platform_app(services)


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(app) as http:
        yield http


def route(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/verify"


def serving(app: FastAPI, page: str, seen: list[str] | None = None) -> None:
    """Replace how the route reads a page: it is given `page` and the web app's loader, and the addresses are kept."""

    async def fetcher() -> verify_install.Fetch:
        async def fetch(url: str) -> tuple[str, Answer]:
            if seen is not None:
                seen.append(url)
            if url.endswith("/sdk/loader.js"):
                return url, Answer(200, httpx.Headers(), b"/* showbug */")
            return url, Answer(200, httpx.Headers(), page.encode())

        return fetch

    app.dependency_overrides[install_routes.page_fetcher] = fetcher


async def test_the_route_checks_a_page_against_the_project(
    app: FastAPI, client: httpx.AsyncClient, world: World
):
    seen: list[str] = []
    page = f'<script src="http://localhost:3000/sdk/loader.js" data-key="{world.a.public_key}" data-api="http://test"></script>'
    serving(app, page, seen)
    response = await client.post(
        route(world), json={"url": world.a.origin + "/"}, headers=bearer(world.a.token)
    )
    body = response.json()
    assert response.status_code == 200 and body["ok"] is True, body
    assert body["origin"] == world.a.origin and [c["check"] for c in body["checks"]][0] == "page"
    assert seen[0] == world.a.origin + "/"  # the server fetched the page itself


async def test_a_page_sent_as_html_is_not_fetched_and_may_be_large(
    app: FastAPI, client: httpx.AsyncClient, world: World
):
    seen: list[str] = []
    serving(app, "", seen)
    html = (
        "<p>"
        + "x" * 200_000
        + "</p>"
        + (
            f'<script src="http://localhost:3000/sdk/loader.js" data-key="{world.a.public_key}" '
            'data-api="http://test"></script>'
        )
    )  # far over the 16 KiB every other route allows
    response = await client.post(
        route(world),
        json={"url": "http://localhost:3000/", "html": html},
        headers=bearer(world.a.token),
    )
    body = response.json()
    assert response.status_code == 200, body
    checks = {c["check"]: c for c in body["checks"]}
    assert checks["page"]["detail"] == "Used the HTML you sent." and checks["tag"]["ok"]
    assert not checks["origin"][
        "ok"
    ]  # localhost:3000 is not this project's origin: the fix says to add it
    assert seen == ["http://localhost:3000/sdk/loader.js"]  # only the loader was fetched
    huge = {"url": PAGE, "html": "x" * 1_500_000}
    response = await client.post(route(world), json=huge, headers=bearer(world.a.token))
    assert_error(response, 413, "too_large")


async def test_a_bad_request_says_which_part(app: FastAPI, client: httpx.AsyncClient, world: World):
    serving(app, "")
    auth = bearer(world.a.token)
    assert_error(
        await client.post(route(world), json={}, headers=auth), 422, "invalid_url", field="url"
    )
    assert_error(
        await client.post(route(world), json={"url": 5}, headers=auth),
        422,
        "invalid_url",
        field="url",
    )
    assert_error(
        await client.post(route(world), json={"url": PAGE, "html": 5}, headers=auth),
        422,
        "invalid",
        field="html",
    )
    assert_error(
        await client.post(route(world), json={"url": "ftp://x"}, headers=auth), 422, "invalid_url"
    )
    assert_error(
        await client.post(
            route(world), content=b"{nope", headers={**auth, "Content-Type": "application/json"}
        ),
        422,
        "invalid",
    )


async def test_who_may_verify(app: FastAPI, client: httpx.AsyncClient, world: World):
    serving(app, "")
    body = {"url": PAGE}
    viewer = await add_member(world.raw, world.a, "viewer")
    assert (
        await client.post(route(world), json=body, headers=bearer(viewer.token))
    ).status_code == 200
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": ["sessions:read"]},
        headers=bearer(world.a.token),
    )
    refused = await client.post(route(world), json=body, headers=bearer(made.json()["token"]))
    assert_error(refused, 403, "insufficient_scope", requiredScope="projects:read")
    assert_error(
        await client.post(route(world), json=body, headers=bearer(world.b.token)), 404, "not_found"
    )
    assert_error(await client.post(route(world), json=body), 401, "unauthenticated")


# --- fetching a page: the same guard a webhook URL gets --------------------------------------------------

HOSTS = {
    "page.example": ["93.184.216.34"],
    "www.page.example": ["93.184.216.35"],
    "internal.example": ["10.0.0.5"],
    "mixed.example": ["93.184.216.34", "127.0.0.1"],
}


async def resolver(host: str, port: int) -> list[str]:
    try:
        return HOSTS[host]
    except KeyError:
        raise OSError(host) from None


def client_for(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_a_page_is_fetched_from_the_vetted_address_with_its_name_kept():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="<html>hi</html>")

    async with client_for(handler) as client:
        final, answer = await safe_get(
            client, "https://page.example/a?b=1", production=True, resolve=resolver
        )
    assert (
        final == "https://page.example/a?b=1"
        and answer.status == 200
        and answer.body == b"<html>hi</html>"
    )
    (request,) = seen
    assert request.url.host == "93.184.216.34"  # the address that was checked, not a second lookup
    assert request.headers["host"] == "page.example"
    assert (
        request.extensions["sni_hostname"] == "page.example"
    )  # the certificate is checked against the name


@pytest.mark.parametrize(
    "host", ["internal.example", "mixed.example", "127.0.0.1", "169.254.169.254"]
)
async def test_a_page_on_a_private_address_is_never_requested_in_production(host: str):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("a request went out")

    async with client_for(handler) as client:
        with pytest.raises(UnsafeUrl) as refused:
            await safe_get(client, f"https://{host}/", production=True, resolve=resolver)
    assert refused.value.reason == "private_address"


async def test_development_may_fetch_local_pages_and_production_only_https():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="ok")

    async with client_for(handler) as client:
        _, answer = await safe_get(
            client, "http://127.0.0.1:3000/", production=False, resolve=resolver
        )
        assert answer.status == 200
        with pytest.raises(UnsafeUrl) as refused:
            await safe_get(client, "http://page.example/", production=True, resolve=resolver)
        assert refused.value.reason == "https_required"
        with pytest.raises(UnsafeUrl) as unknown:
            await safe_get(client, "https://nowhere.example/", production=True, resolve=resolver)
        assert unknown.value.reason == "unresolvable"


async def test_a_redirect_is_followed_by_hand_and_every_hop_is_vetted():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["host"])
        if request.headers["host"] == "page.example":
            return httpx.Response(301, headers={"location": "https://www.page.example/home"})
        return httpx.Response(200, text="home")

    async with client_for(handler) as client:
        final, answer = await safe_get(
            client, "https://page.example/", production=True, resolve=resolver
        )
    assert final == "https://www.page.example/home" and answer.body == b"home"
    assert seen == ["page.example", "www.page.example"]


async def test_a_redirect_into_the_private_network_is_refused_not_fetched():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers["host"])
        return httpx.Response(302, headers={"location": "https://internal.example/admin"})

    async with client_for(handler) as client:
        with pytest.raises(UnsafeUrl) as refused:
            await safe_get(client, "https://page.example/", production=True, resolve=resolver)
    assert refused.value.reason == "private_address" and calls == ["page.example"]


async def test_a_redirect_loop_ends_and_a_big_page_is_cut():
    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://page.example/again"})

    async with client_for(loop) as client:
        with pytest.raises(UnsafeUrl):
            await safe_get(
                client, "https://page.example/", production=True, resolve=resolver, hops=3
            )

    def big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 5000)

    async with client_for(big) as client:
        _, answer = await safe_get(
            client, "https://page.example/", production=True, resolve=resolver, max_bytes=1000
        )
    assert len(answer.body) == 1000


async def test_the_answer_is_json_the_cli_and_mcp_can_use(
    app: FastAPI, client: httpx.AsyncClient, world: World
):
    serving(app, "<html></html>")
    response = await client.post(route(world), json={"url": PAGE}, headers=bearer(world.a.token))
    body = response.json()
    assert set(body) == {"ok", "url", "origin", "checks"}
    for item in body["checks"]:
        assert set(item) == {"check", "ok", "fix", "detail"} and isinstance(item["ok"], bool)
        assert (item["fix"] is None) == item["ok"] or item["detail"].startswith("Not checked")
    json.dumps(body)
