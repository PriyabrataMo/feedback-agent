"""
The documentation, for an agent: the MCP tools `search_docs` and `get_doc`, offered to every token.

The docs live in the web app, so this reads them the way any reader can: `<DASHBOARD_BASE_URL>/llms-full.txt`, every page
as Markdown, each behind a `<!-- page: /docs/<slug> -->` line (apps/web/src/app/docs/_lib/markdown-pages.ts). The file is
fetched at most once in `CACHE_SECONDS`, and the last good copy is served while the docs site cannot be reached.

Nothing a caller sends is ever used as an address. `get_doc` only looks a path up among the pages already read, and an
absolute URL is accepted only to take the path out of it when it is on this site's own origin, so no input can make
this server fetch another host.
"""

import asyncio
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI

from .config import Settings
from .routes.mcp import LocalTool, register_local_tool
from .tenancy.dashboard_auth import Actor
from .tenancy.errors import DomainError, Invalid, NotFound

log = logging.getLogger("showbug.docs")

CACHE_SECONDS: Final = 600.0
RETRY_SECONDS: Final = (
    30.0  # after a failed refresh the old copy is served this long before trying again
)
MAX_BYTES: Final = 5_000_000
SNIPPET_CHARS: Final = 280
DEFAULT_LIMIT: Final = 5
MAX_LIMIT: Final = 10
FETCH_TIMEOUT: Final = httpx.Timeout(5.0, connect=3.0)

type Fetch = Callable[[], Awaitable[str]]


class DocsUnavailable(Exception):
    """The docs site did not answer with its pages."""


# --- reading the pages --------------------------------------------------------------------------------

_MARKER = re.compile(r"^<!-- page: (/docs(?:/[a-z0-9-]+)?) -->[ \t]*$", re.MULTILINE)
_WORD = re.compile(r"[a-z0-9]+")
_STOP: Final = frozenset(
    "a an and are as at be by can do does for from how i in is it of on or that the this to "
    "was what when where which who why with you your".split()
)


def _stem(word: str) -> str:
    """Plurals match their singular, on both sides: `keys` finds `key`. Nothing cleverer is needed."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _terms(text: str, *, keep_stop: bool = False) -> list[str]:
    return [
        _stem(word)
        for word in _WORD.findall(text.lower())
        if (keep_stop or word not in _STOP) and (len(word) > 1 or word.isdigit())
    ]


@dataclass(frozen=True, slots=True)
class Page:
    path: str  # /docs/install
    title: str
    url: str
    markdown: str
    words: Counter[str]
    title_words: frozenset[str]
    heading_words: frozenset[str]
    flat: str  # the words alone, for finding a phrase


def parse(text: str, site: str) -> dict[str, Page]:
    """The pages of an `llms-full.txt`, by path. Anything before the first marker, or after a bad one, is not a page."""
    marks = list(_MARKER.finditer(text))
    site = site.rstrip("/")
    pages: dict[str, Page] = {}
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        markdown = text[mark.end() : end].strip() + "\n"
        path = mark.group(1)
        heading = re.match(r"# (.+)", markdown)
        source = re.search(r"^Source: (https?://\S+)$", markdown, re.MULTILINE)
        sections = " ".join(re.findall(r"^#{2,6} (.+)$", markdown, re.MULTILINE))
        title = heading.group(1).strip() if heading else path
        pages[path] = Page(
            path=path,
            title=title,
            url=source.group(1) if source else f"{site}{path}",
            markdown=markdown,
            words=Counter(_terms(markdown)),
            title_words=frozenset(_terms(title)),
            heading_words=frozenset(_terms(sections)),
            flat=" ".join(_WORD.findall(markdown.lower())),
        )
    return pages


class DocsIndex:
    """The docs pages, fetched when asked for and kept for a while."""

    def __init__(self, fetch: Fetch, site: str, *, monotonic: Callable[[], float] = time.monotonic):
        self._fetch, self.site, self._monotonic = fetch, site.rstrip("/"), monotonic
        self._pages: dict[str, Page] | None = None
        self._fresh_until = 0.0
        self._lock = asyncio.Lock()  # one refresh at a time, whoever asks

    async def pages(self) -> dict[str, Page]:
        """The pages. Raises DocsUnavailable only when there has never been a good copy to fall back on."""
        if self._pages is not None and self._monotonic() < self._fresh_until:
            return self._pages
        async with self._lock:
            now = self._monotonic()
            if self._pages is not None and now < self._fresh_until:
                return self._pages  # another caller refreshed while this one waited
            try:
                pages = parse(await self._fetch(), self.site)
                if not pages:
                    raise DocsUnavailable("the answer holds no docs pages")
            except DocsUnavailable as error:
                if self._pages is None:
                    raise
                log.warning("docs not refreshed, serving the last copy: %s", error)
                self._fresh_until = now + RETRY_SECONDS
                return self._pages
            self._pages, self._fresh_until = pages, now + CACHE_SECONDS
            return pages


def site_fetch(client: httpx.AsyncClient, url: str) -> Fetch:
    """Reads `url` (always the configured docs site, never an address a caller gave), size-capped."""

    async def fetch() -> str:
        try:
            async with client.stream(
                "GET",
                url,
                timeout=FETCH_TIMEOUT,
                headers={"Accept": "text/plain, text/markdown"},
                follow_redirects=True,
            ) as response:
                if response.status_code != 200:
                    raise DocsUnavailable(f"HTTP {response.status_code}")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise DocsUnavailable("the answer is too large")
        except (httpx.HTTPError, ValueError) as error:
            raise DocsUnavailable(type(error).__name__) from error
        return body.decode("utf-8", "replace")

    return fetch


def docs_index(app: FastAPI) -> DocsIndex:
    """This app's docs. A test replaces `app.state.docs_index` with one that reads a fake."""
    index: DocsIndex | None = getattr(app.state, "docs_index", None)
    if index is None:
        settings: Settings = app.state.settings
        site = settings.dashboard_base_url.rstrip("/")
        client: httpx.AsyncClient = app.state.ticket_http
        index = app.state.docs_index = DocsIndex(site_fetch(client, f"{site}/llms-full.txt"), site)
    return index


async def _pages(app: FastAPI) -> dict[str, Page]:
    index = docs_index(app)
    try:
        return await index.pages()
    except DocsUnavailable:
        raise DomainError(
            "docs_unavailable",
            status=503,
            message="The documentation could not be reached just now. Read it at "
            f"{index.site}/docs, or all of it at {index.site}/llms-full.txt, and try this tool again later.",
        ) from None


# --- search_docs --------------------------------------------------------------------------------------


def _snippet(page: Page, terms: list[str]) -> str:
    """About SNIPPET_CHARS of the page around the densest spot of the query's words."""
    text = page.markdown
    # Past the title, the source line and the one-line description.
    header = re.search(r"\n\n> .*\n\n", text)
    floor = header.end() if header and header.start() < 800 else 0
    hits = sorted(
        (found.start() + floor, i)
        for i, term in enumerate(terms)
        for found in re.finditer(r"\b" + re.escape(term) + r"\w*", text[floor:], re.IGNORECASE)
    )[:300]
    if not hits:
        lo = floor
    else:

        def covers(spot: int) -> tuple[int, int]:
            window = range(spot - 60, spot - 60 + SNIPPET_CHARS)
            return -len({i for at, i in hits if at in window}), spot

        lo = max(floor, min((at for at, _ in hits), key=covers) - 60)
    hi = min(len(text), lo + SNIPPET_CHARS)
    chunk = text[lo:hi]
    if lo > floor:
        chunk = re.sub(r"^\S*\s", "", chunk, count=1)  # a word cut in two
    if hi < len(text):
        chunk = re.sub(r"\s\S*$", "", chunk, count=1)
    return f"{'…' if lo > floor else ''}{' '.join(chunk.split())}{'…' if hi < len(text) else ''}"


def search(pages: dict[str, Page], query: str, limit: int) -> list[dict[str, Any]]:
    """
    The best pages for `query`, best first. A page scores for each query word it has (rarer words count more, a word
    in the title or a heading counts much more), less if it lacks some of them, and more if it has the phrase whole.
    """
    terms = list(dict.fromkeys(_terms(query))) or list(dict.fromkeys(_terms(query, keep_stop=True)))
    if not terms:
        return []
    phrase = " ".join(_WORD.findall(query.lower()))
    having = {t: sum(1 for page in pages.values() if t in page.words) for t in terms}
    ranked: list[tuple[float, Page]] = []
    for page in pages.values():
        found = [t for t in terms if t in page.words]
        if not found:
            continue
        score = sum(
            math.log(1 + len(pages) / having[t])
            * (
                math.log1p(page.words[t])
                + (4 if t in page.title_words else 0)
                + (2 if t in page.heading_words else 0)
            )
            for t in found
        )
        score *= 0.5 + 0.5 * len(found) / len(terms)
        if len(terms) > 1 and phrase in page.flat:
            score += 3
        ranked.append((score, page))
    ranked.sort(key=lambda row: (-row[0], row[1].path))
    return [
        {
            "path": page.path,
            "title": page.title,
            "url": page.url,
            "snippet": _snippet(page, terms),
            "score": round(score, 2),
        }
        for score, page in ranked[:limit]
    ]


async def _search_docs(app: FastAPI, actor: Actor, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args["query"]).strip()
    if not _terms(query, keep_stop=True):
        raise Invalid(
            "invalid", field="query", message="`query` must contain a word to search for."
        )
    return {"results": search(await _pages(app), query, int(args.get("limit", DEFAULT_LIMIT)))}


# --- get_doc ------------------------------------------------------------------------------------------


def _origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url)
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        return None
    return parts.scheme, parts.hostname.lower(), port


def _refused() -> Invalid:
    return Invalid("invalid_docs_path", field="path")


def doc_path(raw: str, site: str) -> str:
    """
    `/docs/install` from `/docs/install`, `install`, `docs/install.md`, or `<this site>/docs/install`. The overview is
    `/docs`. Anything that is not a docs page of this site is refused before any page is read.
    """
    value = raw.strip()
    if not value or len(value) > 300 or any(ord(c) < 32 or c == "\\" for c in value):
        raise _refused()
    if "://" in value or value.lower().startswith(("http:", "https:")):
        if (origin := _origin(value)) is None or origin != _origin(site):
            raise _refused()
        value = urlsplit(value).path
    elif value.startswith("//"):
        raise _refused()
    value = re.split(r"[?#]", value, maxsplit=1)[0].lower().removesuffix(".md")
    parts = [part for part in value.split("/") if part]
    if parts[:1] == ["docs"]:
        parts = parts[1:]
    if len(parts) > 1 or any(not re.fullmatch(r"[a-z0-9-]+", part) for part in parts):
        raise _refused()
    slug = parts[0] if parts else "index"
    return "/docs" if slug == "index" else f"/docs/{slug}"


async def _get_doc(app: FastAPI, actor: Actor, args: dict[str, Any]) -> dict[str, Any]:
    path = doc_path(str(args["path"]), docs_index(app).site)
    pages = await _pages(app)
    page = pages.get(path)
    if page is None:
        raise NotFound("docs_page_not_found", field="path", allowed=sorted(pages))
    return {"path": page.path, "title": page.title, "url": page.url, "markdown": page.markdown}


# --- the tools ----------------------------------------------------------------------------------------

_RESULT: Final = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The page's path: pass it to get_doc."},
        "title": {"type": "string"},
        "url": {"type": "string", "description": "The page in a browser."},
        "snippet": {"type": "string", "description": "The text around the best match."},
        "score": {"type": "number", "description": "Higher is a better match."},
    },
    "required": ["path", "title", "url", "snippet", "score"],
    "additionalProperties": False,
}

SEARCH_DOCS: Final = LocalTool(
    name="search_docs",
    title="Search the Showbug docs",
    description=(
        "Search Showbug's documentation (installing the widget, configuration, privacy and masking, tickets, "
        "integrations, the REST API, API tokens, the CLI, this MCP server, limits, troubleshooting) and get the "
        "best-matching pages, each with a snippet of the text that matched. Then call `get_doc` with a result's "
        "`path` to read the whole page."
    ),
    schema={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "What to look for, in a few words: `idempotency key`, `webhook signature`, "
                "`CORS error`.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "description": f"How many pages to return (default {DEFAULT_LIMIT}).",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    handler=_search_docs,
    output_schema={
        "type": "object",
        "properties": {"results": {"type": "array", "items": _RESULT}},
        "required": ["results"],
        "additionalProperties": False,
    },
    open_world=True,
)

GET_DOC: Final = LocalTool(
    name="get_doc",
    title="Read a Showbug docs page",
    description=(
        "Read one page of Showbug's documentation as Markdown. `path` is a docs page as `search_docs` returns it "
        "(`/docs/install`), its short name (`install`, `rest-api`, `cli`, `mcp`), or its full URL on the docs site; "
        "`/docs` is the overview."
    ),
    schema={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "minLength": 1,
                "maxLength": 300,
                "description": "`/docs/install`, `install`, or the page's URL.",
            }
        },
        "required": ["path"],
        "additionalProperties": False,
    },
    handler=_get_doc,
    output_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "title": {"type": "string"},
            "url": {"type": "string", "description": "The page in a browser."},
            "markdown": {"type": "string", "description": "The whole page: title, source, text."},
        },
        "required": ["path", "title", "url", "markdown"],
        "additionalProperties": False,
    },
    open_world=True,
)


def register() -> None:
    """Offer both tools to every token. Safe to call again."""
    register_local_tool(SEARCH_DOCS)
    register_local_tool(GET_DOC)
