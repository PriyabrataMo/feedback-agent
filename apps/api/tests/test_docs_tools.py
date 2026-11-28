"""
`search_docs` and `get_doc`: the documentation, for an agent. The docs live in the web app, so these read its
`/llms-full.txt`; here that file is a string and the site is a fake, so nothing touches the network. What matters:
the right page comes first, a path can name a page and never an address, the pages are cached and survive the docs
site being down, and both tools work through the real `/mcp` like any other tool.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, bearer, make_platform_app
from fastapi import FastAPI
from tenancy_kit import World

from app import docs_tools
from app.docs_tools import (
    CACHE_SECONDS,
    RETRY_SECONDS,
    DocsIndex,
    DocsUnavailable,
    doc_path,
    parse,
    search,
    site_fetch,
)
from app.state import Services
from app.tenancy.errors import Invalid

SITE = "https://docs.test"


def page(path: str, title: str, description: str, *blocks: str) -> str:
    """One page as `/llms-full.txt` holds it (apps/web/src/app/docs/_lib/markdown-pages.ts)."""
    head = f"<!-- page: {path} -->\n# {title}\n\nSource: {SITE}{path}\n\n> {description}\n\n"
    return head + "\n\n".join(blocks) + "\n"


LLMS = "\n".join(
    [
        "Preface before the first page is not a page.\n",
        page(
            "/docs",
            "Overview",
            "What Showbug does, what it records and how a report reaches your team.",
            "## What Showbug does",
            "Showbug adds a **Report a problem** button to your web app. A user shares the tab.",
        ),
        page(
            "/docs/install",
            "Install",
            "Add the widget with a script tag, in React, or in a Next.js App Router app.",
            "## Plain HTML",
            "Add the script before `</body>` on every page that should show the button. It loads "
            "asynchronously and does not block your page.",
            '```html\n<script src="https://docs.test/sdk/loader.js" data-key="pk_your_project_key"></script>\n```',
            "## Content Security Policy",
            "Sites without a policy need no change.",
        ),
        page(
            "/docs/api-tokens",
            "API tokens",
            "Give a script, CI job or AI agent its own credential, and choose what it may do.",
            "## Scopes",
            "A token can do what its scopes allow. Scopes are read or write for each resource.",
            "## Expiry",
            "A token lives for 1 to 365 days, then stops working.",
        ),
        page(
            "/docs/rest-api",
            "REST API",
            "Base URL, authentication, errors, pagination and every endpoint.",
            "## Idempotency",
            "If a create times out, send an `Idempotency-Key` header with the create instead. A retry with "
            "the same key gives you the first answer rather than a second resource.",
            "## Rate limits",
            "Each token may make 120 requests a minute. The API token is sent in a header.",
        ),
        page(
            "/docs/cli",
            "CLI",
            "Manage projects, keys, integrations and sessions from a terminal.",
            "## Signing in",
            "Run `showbug login`. The CLI keeps the API token in a file only you can read.",
            "## Install and run",
            "The package is `@showbug/cli`.",
        ),
        page(
            "/docs/troubleshooting",
            "Troubleshooting",
            "The button does not appear, CORS errors, microphone problems.",
            "## CORS errors",
            "The page's origin is not in the project's allowed origins. Add the origin, and the CORS "
            "error goes away.",
        ),
    ]
)


class FakeSite:
    """What the web app answers for `/llms-full.txt`, counting how often it was asked."""

    def __init__(self, text: str = LLMS):
        self.text, self.calls, self.down = text, 0, False

    async def __call__(self) -> str:
        self.calls += 1
        if self.down:
            raise DocsUnavailable("HTTP 502")
        return self.text


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def pages() -> dict[str, docs_tools.Page]:
    return parse(LLMS, SITE)


# --- reading the file -----------------------------------------------------------------------------------


def test_each_page_is_what_follows_its_marker(pages: dict[str, docs_tools.Page]):
    assert list(pages) == [
        "/docs",
        "/docs/install",
        "/docs/api-tokens",
        "/docs/rest-api",
        "/docs/cli",
        "/docs/troubleshooting",
    ]
    install = pages["/docs/install"]
    assert install.title == "Install"
    assert install.url == f"{SITE}/docs/install"
    assert install.markdown.startswith("# Install\n\nSource: https://docs.test/docs/install\n")
    assert "Preface" not in "".join(p.markdown for p in pages.values())
    # Splitting loses nothing: the pages put back are the file, less its preface.
    assert "".join(p.markdown for p in pages.values()).count("<!-- page:") == 0


def test_a_marker_that_is_not_a_docs_path_starts_no_page():
    text = LLMS + "\n<!-- page: /etc/passwd -->\n# Evil\n\nSource: https://evil.test/\n"
    assert "/etc/passwd" not in parse(text, SITE)
    # …and what follows it is not glued onto the page before, because the marker only starts pages it names.
    assert "Evil" in parse(text, SITE)["/docs/troubleshooting"].markdown


def test_a_page_without_a_source_line_is_found_at_its_own_site():
    only = parse("<!-- page: /docs/x -->\n# X\n\nbody\n", "https://elsewhere.test/")
    assert only["/docs/x"].url == "https://elsewhere.test/docs/x"
    assert only["/docs/x"].title == "X"


# --- search ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("idempotency key", "/docs/rest-api"),
        ("Idempotency-Key header", "/docs/rest-api"),
        ("script tag", "/docs/install"),
        ("token scopes", "/docs/api-tokens"),
        ("login", "/docs/cli"),
        ("cors", "/docs/troubleshooting"),
        ("how do I install the widget?", "/docs/install"),
        ("rate limit", "/docs/rest-api"),
    ],
)
def test_the_page_that_is_about_the_words_comes_first(
    pages: dict[str, docs_tools.Page], query: str, first: str
):
    results = search(pages, query, 5)
    assert results[0]["path"] == first, results
    assert [r["score"] for r in results] == sorted((r["score"] for r in results), reverse=True)


def test_a_title_or_heading_beats_a_passing_mention(pages: dict[str, docs_tools.Page]):
    # "token" is in the rest-api page's text and in the API tokens page's title and headings.
    paths = [r["path"] for r in search(pages, "token", 5)]
    assert paths[0] == "/docs/api-tokens"
    assert "/docs/rest-api" in paths


def test_plurals_and_filler_words_make_no_difference(pages: dict[str, docs_tools.Page]):
    assert search(pages, "tokens", 5) == search(pages, "token", 5)
    assert [r["path"] for r in search(pages, "how can I use the keys", 5)] == [
        r["path"] for r in search(pages, "key", 5)
    ]


def test_a_phrase_found_whole_outranks_the_same_words_apart():
    both = parse(
        page("/docs/a", "Alpha", "d", "Send the key with an idempotency header.")
        + page("/docs/b", "Beta", "d", "The idempotency key is one header."),
        SITE,
    )
    assert [r["path"] for r in search(both, "idempotency key", 2)] == ["/docs/b", "/docs/a"]


def test_the_snippet_is_the_text_around_the_match(pages: dict[str, docs_tools.Page]):
    [top] = search(pages, "idempotency key", 1)
    assert "Idempotency-Key" in top["snippet"]
    assert "\n" not in top["snippet"] and len(top["snippet"]) <= 290
    assert top["url"] == f"{SITE}/docs/rest-api" and top["title"] == "REST API"
    long = parse(
        page("/docs/long", "Long", "d", ("filler " * 200) + "needle " + ("filler " * 200)), SITE
    )
    [cut] = search(long, "needle", 1)
    assert cut["snippet"].startswith("…") and cut["snippet"].endswith("…")
    assert "needle" in cut["snippet"] and not cut["snippet"].startswith("… ")


def test_a_snippet_prefers_the_spot_that_has_most_of_the_words():
    text = page(
        "/docs/x",
        "X",
        "d",
        "webhook "
        + ("filler " * 120)
        + "the webhook signature is checked here "
        + ("filler " * 120),
    )
    [hit] = search(parse(text, SITE), "webhook signature", 1)
    assert "webhook signature" in hit["snippet"]


def test_limit_and_nothing_found(pages: dict[str, docs_tools.Page]):
    assert len(search(pages, "token", 2)) == 2
    assert search(pages, "zxqv", 5) == []
    assert search(pages, "", 5) == []
    # Only filler words: still searched, so a question made of nothing else is not an empty answer.
    assert isinstance(search(pages, "how to", 5), list)


# --- which page a path names ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "path"),
    [
        ("/docs/install", "/docs/install"),
        ("install", "/docs/install"),
        ("docs/install", "/docs/install"),
        ("/docs/install/", "/docs/install"),
        ("/docs/install.md", "/docs/install"),
        ("install.md", "/docs/install"),
        ("  /DOCS/Install  ", "/docs/install"),
        ("/docs/install#identify-your-users", "/docs/install"),
        ("/docs/install?x=1", "/docs/install"),
        (f"{SITE}/docs/install", "/docs/install"),
        (f"{SITE}/docs/rest-api.md", "/docs/rest-api"),
        ("HTTPS://DOCS.TEST:443/docs/cli", "/docs/cli"),
        ("/docs", "/docs"),
        ("docs", "/docs"),
        ("/docs/", "/docs"),
        ("index", "/docs"),
        ("/docs/index.md", "/docs"),
        (SITE, "/docs"),
        (f"{SITE}/docs", "/docs"),
    ],
)
def test_a_docs_page_can_be_named_in_every_way_it_is_written(given: str, path: str):
    assert doc_path(given, SITE) == path


@pytest.mark.parametrize(
    "given",
    [
        "",
        "   ",
        "http://169.254.169.254/docs/install",  # another host
        "https://evil.test/docs/install",
        "http://docs.test/docs/install",  # same host, other scheme: not this site's origin
        "https://docs.test:8443/docs/install",
        "https://docs.test@evil.test/docs/install",  # credentials in front of another host
        "https://evil.test\\@docs.test/docs/install",
        "//evil.test/docs/install",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "gopher://docs.test/docs/install",
        "../../etc/passwd",
        "/docs/../../etc/passwd",
        "/docs/%2e%2e/install",
        "/docs/a/b",
        "docs\\install",
        "/docs/install\x00",
        "/docs/in stall",
        "x" * 301,
    ],
)
def test_a_path_that_is_not_a_docs_page_of_this_site_is_refused(given: str):
    with pytest.raises(Invalid) as refused:
        doc_path(given, SITE)
    assert refused.value.code == "invalid_docs_path" and refused.value.field == "path"


# --- the cache ------------------------------------------------------------------------------------------


async def test_the_pages_are_fetched_once_and_kept_until_they_are_stale():
    site, clock = FakeSite(), Clock()
    index = DocsIndex(site, SITE, monotonic=clock)
    first = await index.pages()
    assert await index.pages() is first and site.calls == 1
    clock.now += CACHE_SECONDS - 1
    assert await index.pages() is first and site.calls == 1
    clock.now += 2
    assert await index.pages() is not first and site.calls == 2


async def test_callers_who_arrive_together_share_one_fetch():
    site = FakeSite()

    async def slow() -> str:
        await asyncio.sleep(0.05)
        return await site()

    index = DocsIndex(slow, SITE)
    answers = await asyncio.gather(*(index.pages() for _ in range(8)))
    assert site.calls == 1 and all(a is answers[0] for a in answers)


async def test_the_last_good_copy_is_served_while_the_site_is_down():
    site, clock = FakeSite(), Clock()
    index = DocsIndex(site, SITE, monotonic=clock)
    good = await index.pages()
    site.down = True
    clock.now += CACHE_SECONDS + 1
    assert await index.pages() is good and site.calls == 2  # tried, failed, kept the copy
    # …and does not hammer a site that is down: the next try is a moment away.
    assert await index.pages() is good and site.calls == 2
    clock.now += RETRY_SECONDS + 1
    site.down = False
    assert await index.pages() is not good and site.calls == 3


async def test_with_no_copy_a_site_that_is_down_is_an_error_and_is_asked_again():
    site = FakeSite()
    site.down = True
    index = DocsIndex(site, SITE)
    with pytest.raises(DocsUnavailable):
        await index.pages()
    with pytest.raises(DocsUnavailable):
        await index.pages()
    assert site.calls == 2
    site.down = False
    assert "/docs/install" in await index.pages()


async def test_an_answer_with_no_pages_is_not_a_copy_to_keep():
    index = DocsIndex(FakeSite("<html>oops</html>"), SITE)
    with pytest.raises(DocsUnavailable):
        await index.pages()
    clock = Clock()
    site = FakeSite()
    index = DocsIndex(site, SITE, monotonic=clock)
    good = await index.pages()
    site.text = "<html>oops</html>"
    clock.now += CACHE_SECONDS + 1
    assert await index.pages() is good


# --- reading the site -----------------------------------------------------------------------------------


def client_for(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_the_site_is_read_at_one_address_and_nowhere_else():
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url}")
        return httpx.Response(200, text=LLMS)

    async with client_for(answer) as client:
        text = await site_fetch(client, f"{SITE}/llms-full.txt")()
    assert text == LLMS and seen == [f"GET {SITE}/llms-full.txt"]


@pytest.mark.parametrize(
    "answer",
    [
        lambda request: httpx.Response(404),
        lambda request: httpx.Response(502),
        lambda request: httpx.Response(200, content=b"x" * (docs_tools.MAX_BYTES + 1)),
    ],
    ids=["missing", "bad gateway", "too large"],
)
async def test_a_site_that_does_not_give_its_pages_is_unavailable(answer: Any):
    async with client_for(answer) as client:
        with pytest.raises(DocsUnavailable):
            await site_fetch(client, f"{SITE}/llms-full.txt")()


async def test_a_site_that_cannot_be_reached_is_unavailable_without_saying_why():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret-host.internal refused the connection")

    async with client_for(refuse) as client:
        with pytest.raises(DocsUnavailable) as caught:
            await site_fetch(client, f"{SITE}/llms-full.txt")()
    assert "secret-host" not in str(caught.value)


# --- the tools, through /mcp ----------------------------------------------------------------------------


@pytest.fixture
def site() -> FakeSite:
    return FakeSite()


@pytest_asyncio.fixture
async def app(services: Services, site: FakeSite) -> FastAPI:
    built = make_platform_app(services)
    built.state.docs_index = DocsIndex(site, SITE)
    return built


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(app) as http:
        yield http


async def token_for(client: httpx.AsyncClient, world: World, *scopes: str) -> str:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": list(scopes)},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    return made.json()["token"]


async def rpc(
    client: httpx.AsyncClient, token: str, method: str, params: Any = None
) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    response = await client.post("/mcp", json=message, headers=bearer(token))
    assert response.status_code == 200, response.text
    return response.json()


async def call(
    client: httpx.AsyncClient, token: str, name: str, arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    return (await rpc(client, token, "tools/call", {"name": name, "arguments": arguments or {}}))[
        "result"
    ]


async def test_every_token_is_offered_both_tools_whatever_its_scopes(
    client: httpx.AsyncClient, world: World
):
    narrow = await token_for(client, world, "audit:read")
    tools = {t["name"]: t for t in (await rpc(client, narrow, "tools/list"))["result"]["tools"]}
    assert {"search_docs", "get_doc"} <= set(tools)
    for name in ("search_docs", "get_doc"):
        tool = tools[name]
        assert tool["annotations"] == {
            "title": tool["title"],
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
        schema = tool["inputSchema"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"])
        assert "$ref" not in json.dumps(schema) and '"title"' not in json.dumps(schema)
        assert tool["outputSchema"]["type"] == "object" and tool["description"].strip()
    assert tools["search_docs"]["inputSchema"]["required"] == ["query"]
    assert tools["get_doc"]["inputSchema"]["required"] == ["path"]


async def test_search_docs_answers_with_the_pages_as_json(
    client: httpx.AsyncClient, world: World, site: FakeSite
):
    token = await token_for(client, world, "org:read")
    result = await call(client, token, "search_docs", {"query": "idempotency key", "limit": 2})
    assert result["isError"] is False
    found = result["structuredContent"]["results"]
    assert found[0]["path"] == "/docs/rest-api" and len(found) <= 2
    assert set(found[0]) == {"path", "title", "url", "snippet", "score"}
    # The text is the same answer, compact, for a client that ignores structured content.
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    assert (
        ", " not in result["content"][0]["text"][:40] and "\n" not in result["content"][0]["text"]
    )
    # Nothing found is an answer, not an error.
    empty = await call(client, token, "search_docs", {"query": "zxqv"})
    assert empty["isError"] is False and empty["structuredContent"] == {"results": []}
    assert site.calls == 1  # two searches, one read of the docs


async def test_search_docs_returns_five_pages_unless_asked_for_more_or_fewer(
    client: httpx.AsyncClient, world: World, site: FakeSite
):
    site.text = "".join(
        page(f"/docs/p{i}", f"Page {i}", "About tokens.", "A token.") for i in range(12)
    )
    token = await token_for(client, world, "org:read")

    async def count(**more: Any) -> int:
        result = await call(client, token, "search_docs", {"query": "token", **more})
        return len(result["structuredContent"]["results"])

    assert await count() == docs_tools.DEFAULT_LIMIT == 5
    assert await count(limit=1) == 1
    assert await count(limit=docs_tools.MAX_LIMIT) == docs_tools.MAX_LIMIT == 10


async def test_get_doc_returns_the_whole_page(client: httpx.AsyncClient, world: World):
    token = await token_for(client, world, "org:read")
    for given in ("/docs/install", "install", f"{SITE}/docs/install.md"):
        result = await call(client, token, "get_doc", {"path": given})
        assert result["isError"] is False, given
        doc = result["structuredContent"]
        assert doc["path"] == "/docs/install" and doc["title"] == "Install"
        assert doc["url"] == f"{SITE}/docs/install"
        assert doc["markdown"].startswith("# Install\n\nSource: https://docs.test/docs/install\n")
        assert '<script src="https://docs.test/sdk/loader.js"' in doc["markdown"]
    overview = await call(client, token, "get_doc", {"path": "/docs"})
    assert overview["structuredContent"]["title"] == "Overview"


async def test_an_unknown_page_says_which_pages_there_are(client: httpx.AsyncClient, world: World):
    token = await token_for(client, world, "org:read")
    result = await call(client, token, "get_doc", {"path": "nope"})
    assert result["isError"] is True and "structuredContent" not in result
    error = json.loads(result["content"][0]["text"])["error"]
    assert error["code"] == "docs_page_not_found" and error["field"] == "path"
    assert error["allowed"] == sorted(parse(LLMS, SITE))
    assert "search_docs" in error["message"]


@pytest.mark.parametrize(
    "path",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://evil.test/docs/install",
        "//evil.test/docs/install",
        "file:///etc/passwd",
        "../../etc/passwd",
        "https://docs.test@evil.test/docs/install",
    ],
)
async def test_no_path_can_make_the_server_read_anything_else(
    client: httpx.AsyncClient, world: World, site: FakeSite, path: str
):
    token = await token_for(client, world, "org:read")
    result = await call(client, token, "get_doc", {"path": path})
    assert result["isError"] is True
    error = json.loads(result["content"][0]["text"])["error"]
    assert error["code"] == "invalid_docs_path" and error["field"] == "path"
    assert path not in result["content"][0]["text"]  # what was sent is not echoed back
    assert site.calls == 0  # refused before the docs were even read


async def test_wrong_arguments_are_named_not_guessed_at(client: httpx.AsyncClient, world: World):
    token = await token_for(client, world, "org:read")
    for tool, args, field in [
        ("search_docs", {}, "query"),
        ("search_docs", {"query": 42}, "query"),
        ("search_docs", {"query": "x", "limit": 0}, "limit"),
        ("search_docs", {"query": "x", "limit": 11}, "limit"),
        ("search_docs", {"query": "x", "limit": "5"}, "limit"),
        ("search_docs", {"query": "x", "extra": 1}, "extra"),
        ("get_doc", {"path": 42}, "path"),
        ("get_doc", {"path": ["install"]}, "path"),
    ]:
        result = await call(client, token, tool, args)
        assert result["isError"] is True, (tool, args)
        assert json.loads(result["content"][0]["text"])["error"]["field"] == field, (tool, args)
    # A query that holds no word at all is refused by the tool itself.
    blank = await call(client, token, "search_docs", {"query": " ?! "})
    assert json.loads(blank["content"][0]["text"])["error"]["field"] == "query"


async def test_when_the_docs_site_is_down_the_error_says_where_to_read_them(
    client: httpx.AsyncClient, world: World, site: FakeSite
):
    token = await token_for(client, world, "org:read")
    site.down = True
    for tool, args in (("search_docs", {"query": "token"}), ("get_doc", {"path": "install"})):
        result = await call(client, token, tool, args)
        assert result["isError"] is True
        error = json.loads(result["content"][0]["text"])["error"]
        assert error["code"] == "docs_unavailable"
        assert f"{SITE}/docs" in error["message"] and f"{SITE}/llms-full.txt" in error["message"]
        assert "HTTP 502" not in result["content"][0]["text"]
    site.down = False
    assert (await call(client, token, "get_doc", {"path": "install"}))["isError"] is False


async def test_only_an_api_token_reaches_them(client: httpx.AsyncClient, world: World):
    refused = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_doc"}},
        headers=bearer(world.a.token),  # a dashboard sign-in is not an MCP credential
    )
    assert refused.status_code == 401


async def test_without_a_fake_the_docs_are_read_from_the_dashboard_origin(
    services: Services, world: World
):
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=LLMS)

    app = make_platform_app(services)  # no docs_index injected: the real wiring
    app.state.ticket_http = client_for(answer)
    async with api_client(app) as http:
        token = await token_for(http, world, "org:read")
        result = await call(http, token, "get_doc", {"path": "install"})
    assert result["isError"] is False
    origin = services.settings.dashboard_base_url.rstrip("/")
    assert asked == [f"{origin}/llms-full.txt"]
