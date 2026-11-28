"""
The environment a report came from, kept on the session from the day it starts so any list can filter by it.

`session_env` builds it from what the server sees (the User-Agent, the page address) and the little the widget sends
(viewport, language and the snippet's `data-release` and `data-environment`); the widget is untrusted, so each value is
checked and a value that does not fit is dropped, never stored. A key with no value is left out, which is also what
keeps the partial indexes (migration 0012) small. `facet_filter` is the list's exact-match query parameters, and
`facet_counts` the most common values of each facet for the filter pickers.
"""

import re
from collections.abc import Mapping
from typing import Annotated, Any, Final

from fastapi import Depends, Query

from ..http import as_int
from ..tenancy.errors import Invalid
from ..tenancy.ids import is_id
from . import fingerprint, ua

# Facet name -> the stored field it is read from. The first six are about the visit, the last three about the person.
FIELDS: Final = {
    "browser": "env.browser",
    "os": "env.os",
    "device": "env.device",
    "release": "env.release",
    "environment": "env.environment",
    "host": "env.host",
    "page": "env.page",
    "user": "end_user.userId",
    "account": "end_user.accountId",
}
_RELEASE: Final = re.compile(r"[\w.+\-/@:]{1,64}")
_ENVIRONMENT: Final = re.compile(r"[a-z0-9][a-z0-9_.-]{0,31}")
_LANGUAGE: Final = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}")
VALUE_MAX: Final = 200


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    return "".join(c for c in value if c.isprintable()).strip()[:limit] or None


def _matching(
    value: object, limit: int, pattern: re.Pattern[str], *, lower: bool = False
) -> str | None:
    text = _text(value, limit)
    text = text.lower() if text and lower else text
    return text if text and pattern.fullmatch(text) else None


def _viewport(value: object) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        return None
    width, height = as_int(value.get("width")), as_int(value.get("height"))
    if width is None or height is None or not (1 <= width <= 20_000 and 1 <= height <= 20_000):
        return None
    return {"width": width, "height": height}


def session_env(user_agent: str, url: str, client: object) -> dict[str, Any]:
    """`url` is the masked page address; `client` is the widget's `env` object, whatever it sent."""
    agent = ua.parse(user_agent)
    host, page = fingerprint.split_url(url)
    sent = client if isinstance(client, Mapping) else {}
    env: dict[str, Any] = {
        "browser": agent.browser,
        "browserVersion": agent.browser_version,
        "os": agent.os,
        "osVersion": agent.os_version,
        "device": agent.device,
        "viewport": _viewport(sent.get("viewport")),
        "language": _matching(sent.get("language"), 35, _LANGUAGE),
        "release": _matching(sent.get("release"), 64, _RELEASE),
        "environment": _matching(sent.get("environment"), 32, _ENVIRONMENT, lower=True),
        "host": host,
        "page": page,
    }
    return {key: value for key, value in env.items() if value is not None}


# --- filtering a list by them -----------------------------------------------------------------------------


def _exact(what: str) -> Any:
    return Query(max_length=VALUE_MAX, description=f"Only sessions {what}, exactly.")


Browser = Annotated[str | None, _exact("in this browser, such as `Chrome`")]
Os = Annotated[str | None, _exact("on this operating system, such as `macOS`")]
Device = Annotated[str | None, _exact("on this kind of device: `desktop`, `mobile` or `tablet`")]
Release = Annotated[str | None, _exact("from this release (the snippet's `data-release`)")]
Environment = Annotated[str | None, _exact("from this environment (`data-environment`)")]
Host = Annotated[str | None, _exact("on this site, such as `app.example.com`")]
Page = Annotated[
    str | None, _exact("on this page, such as `/orders/:id` (ids in a path read as `:id`)")
]
User = Annotated[str | None, _exact("reported by this user id (`Showbug.identify`)")]
Account = Annotated[str | None, _exact("reported from this account id (`Showbug.identify`)")]
Issue = Annotated[str | None, Query(description="Only the reports of this issue (`listIssues`).")]


def facet_filter(
    browser: Browser = None,
    os: Os = None,
    device: Device = None,
    release: Release = None,
    environment: Environment = None,
    host: Host = None,
    page: Page = None,
    user: User = None,
    account: Account = None,
    issue: Issue = None,
) -> dict[str, Any]:
    """The query parameters as a MongoDB filter: each is an exact match, and they all have to hold."""
    wanted = {
        "browser": browser,
        "os": os,
        "device": device,
        "release": release,
        "environment": environment,
        "host": host,
        "page": page,
        "user": user,
        "account": account,
    }
    filter_ = {
        FIELDS[name]: text for name, value in wanted.items() if (text := _text(value, VALUE_MAX))
    }
    if issue:
        if not is_id(issue):
            raise Invalid("invalid_issue", field="issue")
        filter_["issue_id"] = issue
    return filter_


FacetFilter = Annotated[dict[str, Any], Depends(facet_filter)]


# --- counting them ----------------------------------------------------------------------------------------

_PAIRS: Final = [{"k": name, "v": f"${field}"} for name, field in FIELDS.items()]


async def facet_counts(sessions: Any, base: Mapping[str, Any], limit: int) -> dict[str, list[dict]]:
    """
    The `limit` most common values of every facet among the sessions `base` matches, most common first (ties by
    value). One pass over the sessions: each is turned into one (facet, value) pair per facet, then counted.
    """
    rows = await sessions.aggregate(
        [
            {"$match": dict(base)},
            {"$project": {"_id": 0, "pairs": _PAIRS}},
            {"$unwind": "$pairs"},
            {"$match": {"pairs.v": {"$ne": None}}},
            {"$group": {"_id": {"k": "$pairs.k", "v": "$pairs.v"}, "count": {"$sum": 1}}},
            {"$sort": {"count": -1, "_id.v": 1}},
            {
                "$group": {
                    "_id": "$_id.k",
                    "values": {"$push": {"value": "$_id.v", "count": "$count"}},
                }
            },
            {"$project": {"values": {"$slice": ["$values", limit]}}},
        ]
    )
    found = {row["_id"]: row["values"] for row in rows}
    return {name: found.get(name, []) for name in FIELDS}
