"""
Does this page really have the widget, and will Showbug accept reports from it? Six checks, each with the fix when it
fails, so an agent (or `showbug doctor`) can repair the install without a person reading a console:

  page    the page could be read
  tag     the loader script is in it (a plain script tag, or the inline form Next.js renders for next/script)
  key     its key is one of this project's active keys
  api     its `data-api` is this API (without it the loader talks to the web host, which has no API)
  origin  the page's own origin is among the project's allowed origins, which is what the widget's request needs
  loader  the loader script is being served

The page comes from the caller (`html`: the only way to check `localhost` or a page behind a login) or is fetched
here, with the same guard as a customer's webhook URL (app/integrations/ssrf.py). A tag that JavaScript adds to the
page cannot be seen in its HTML: the `tag` check says so rather than guessing.
"""

import re
from collections.abc import Awaitable, Callable
from typing import Any, Final
from urllib.parse import urlsplit

import httpx

from .integrations.ssrf import Answer, UnsafeUrl
from .public_urls import PublicUrls
from .tenancy.errors import Invalid
from .tenancy.origins import normalize_origin

MAX_PAGE_BYTES: Final = 1_000_000

# (final url, what it answered). The route supplies the real one, a test a fake.
type Fetch = Callable[[str], Awaitable[tuple[str, Answer]]]

_LOADER: Final = re.compile(r"""https?:(?://|\\/\\/)[^\s"'<>\\]+?/sdk/loader\.js""")
_KEY: Final = re.compile(r"""data-key["']?\s*[:=]\s*["'](pk_[A-Za-z0-9_-]{6,64})["']""")
_API: Final = re.compile(r"""data-api["']?\s*[:=]\s*["'](https?://[^"'\s<>]+)["']""")


def _check(
    name: str, ok: bool, fix: str | None = None, detail: str | None = None
) -> dict[str, Any]:
    return {"check": name, "ok": ok, "fix": None if ok else fix, "detail": detail}


def _unchecked(name: str) -> dict[str, Any]:
    return _check(name, False, None, "Not checked: the page could not be read.")


def page_origin(url: str) -> str:
    """The origin (`scheme://host[:port]`) of the page's address, in the form the allowed list uses."""
    try:
        parts = urlsplit(url.strip())
        origin = normalize_origin(f"{parts.scheme}://{parts.netloc}") if parts.hostname else None
    except ValueError:
        origin = None
    if origin is None or parts.username is not None:
        raise Invalid("invalid_url", field="url")
    return origin


def _same(a: str, b: str) -> bool:
    return a.rstrip("/").lower() == b.rstrip("/").lower()


def _tag(project: dict[str, Any], html: str) -> dict[str, Any]:
    loader = _LOADER.search(html)
    return _check(
        "tag",
        loader is not None,
        f"Add the code from `get_install_snippet` (CLI: `showbug snippet {project['id']}`) to the page. A tag "
        "that JavaScript adds after the page loads is not in its HTML: open the page in a browser and look "
        "for a request to the loader instead.",
        loader.group(0).replace("\\/", "/") if loader else "No script that loads the widget.",
    )


def _key(project: dict[str, Any], html: str) -> dict[str, Any]:
    status = {k["publicKey"]: k["status"] for k in project["keys"]}
    active = [key for key, state in status.items() if state == "active"]
    found = _KEY.search(html)
    use = f"Use one of this project's active keys: {', '.join(active) or 'none yet: create one'}."
    if found is None:
        return _check(
            "key", False, f"Add `data-key` to the script tag. {use}", "The tag has no `data-key`."
        )
    state = status.get(found.group(1))
    if state == "active":
        return _check("key", True, detail="An active key of this project.")
    reason = (
        "This key is revoked." if state == "revoked" else "This key is not one of this project's."
    )
    return _check("key", False, use, reason)


def _api(urls: PublicUrls, html: str) -> dict[str, Any]:
    found = _API.search(html)
    fix = f'Set `data-api="{urls.api}"` on the script tag.'
    if found is None:
        return _check(
            "api",
            False,
            fix,
            "The tag has no `data-api`: the widget would call the web host, which has no API.",
        )
    if _same(found.group(1), urls.api):
        return _check("api", True, detail=urls.api)
    return _check("api", False, fix, f"`data-api` is {found.group(1)}, not this API.")


async def verify(
    *,
    project: dict[str, Any],
    urls: PublicUrls,
    url: str,
    html: str | None,
    fetch: Fetch,
) -> dict[str, Any]:
    """`project` is `projects.get_project`'s answer: its keys and allowed origins decide most checks."""
    origin = page_origin(url)
    checks: list[dict[str, Any]] = []
    add_origin = f"Allow it: `add_allowed_origin` with origin `{origin}` (CLI: `showbug origins add {project['id']} {origin}`)."

    page_ok, detail = True, "Used the HTML you sent."
    if html is None:
        try:
            _, answer = await fetch(url)
            page_ok = answer.status == 200
            detail = f"HTTP {answer.status}"
            html = answer.body.decode("utf-8", "replace") if page_ok else ""
        except UnsafeUrl as exc:
            page_ok, html = False, ""
            detail = {
                "private_address": "The address is private or internal, which the server will not fetch.",
                "https_required": "Only https pages can be fetched.",
                "unresolvable": "The host does not resolve.",
            }.get(exc.reason, "That is not a page address the server can fetch.")
        except (httpx.HTTPError, TimeoutError):
            page_ok, html, detail = False, "", "The page did not answer."
    checks.append(
        _check(
            "page",
            page_ok,
            "Pass the page's HTML as `html` (the CLI does: `showbug doctor <project> --url ...`), or use "
            "a public https address the server can reach.",
            detail,
        )
    )
    text = html or ""

    if not page_ok:
        checks += [_unchecked("tag"), _unchecked("key"), _unchecked("api")]
    else:
        checks += [_tag(project, text), _key(project, text), _api(urls, text)]
    allowed = origin in project["allowedOrigins"]
    checks.append(
        _check(
            "origin", allowed, add_origin, f"{origin} is not allowed." if not allowed else origin
        )
    )
    try:
        _, served = await fetch(urls.loader)
        served_ok = served.status == 200 and b"showbug" in served.body.lower()
        loader_detail = f"HTTP {served.status}"
    except (UnsafeUrl, httpx.HTTPError, TimeoutError):
        served_ok, loader_detail = False, "The loader could not be fetched."
    checks.append(
        _check(
            "loader",
            served_ok,
            f"The loader is not being served at {urls.loader}: the web app may be down or misconfigured.",
            loader_detail,
        )
    )
    return {"ok": all(c["ok"] for c in checks), "url": url, "origin": origin, "checks": checks}
