"""
Which reports are the same problem.

A finished session is reduced to a signature: the page it happened on, the request that failed most often and the console
error logged most often. Ids, numbers and addresses are blurred out of each, so `/orders/41` and `/orders/97`, or `timed out
after 3000ms` and `timed out after 5000ms`, are one thing. Reports with the same signature on the same project are one
issue (`issue_id`): the id is a hash of the signature, so nothing has to be looked up or stored to group them, and a
group can be re-computed from its sessions at any time. Reports with no error and no failed request still group by page.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, Final
from urllib.parse import urlsplit

_UUID: Final = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_HEX: Final = re.compile(r"[0-9a-fA-F]{16,}")
_PREFIXED: Final = re.compile(r"[a-z]{2,6}_[A-Za-z0-9]{8,}")  # ses_0123abcd, prj_...
_TOKEN: Final = re.compile(
    r"(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_-]{20,}"
)  # a long mix of letters and digits
_URL: Final = re.compile(r"https?://\S+")
_LONG_HEX: Final = re.compile(r"\b[0-9a-fA-F]{8,}\b")
_NUMBER: Final = re.compile(r"\d+(?:\.\d+)?")
_REQUEST: Final = re.compile(r"(\S+) (\S+) (.+)")

PAGE_MAX: Final = 200
ERROR_MAX: Final = 160


def _is_id(segment: str) -> bool:
    return segment.isdigit() or any(p.fullmatch(segment) for p in (_UUID, _HEX, _PREFIXED, _TOKEN))


def normalise_path(path: str) -> str:
    """`/orders/41/edit/` is `/orders/:id/edit`: an id in a path says which row, not which page."""
    out = "/".join(":id" if _is_id(part) else part for part in path.split("/"))
    return (out.rstrip("/") or "/")[:PAGE_MAX]


def split_url(url: object) -> tuple[str | None, str | None]:
    """The host and the normalised path of a (masked) URL; a route-like `#/hash` is part of the page."""
    if not isinstance(url, str) or not url:
        return None, None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None, None
    path = normalise_path(parts.path or "/")
    route = parts.fragment.removeprefix("!")
    if route.startswith("/"):
        path = f"{path}#{normalise_path(route)}"[:PAGE_MAX]
    return (parts.hostname or None), path


def _request(entry: Mapping[str, Any], host: str | None) -> str | None:
    status = entry.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or (0 < status < 400):
        return None
    request_host, path = split_url(entry.get("url"))
    if path is None:
        return None
    path = path.split("#", 1)[0]
    where = path if request_host in (None, host) else f"{request_host}{path}"
    method = str(entry.get("method") or "GET").upper()[:10]
    return f"{method} {where} {status if status else 'network error'}"


def normalise_error(message: object) -> str | None:
    """The first line of a console error with addresses, hex ids and numbers blurred."""
    text = next((line.strip() for line in str(message or "").splitlines() if line.strip()), "")
    for pattern, blur in ((_URL, "<url>"), (_LONG_HEX, "<id>"), (_NUMBER, "#")):
        text = pattern.sub(blur, text)
    return text[:ERROR_MAX] or None


def _most_common(values: Iterable[str | None]) -> str | None:
    """The value seen most often; of those, the one seen last (the entries are in time order)."""
    seen = [v for v in values if v]
    if not seen:
        return None
    last = {v: i for i, v in enumerate(seen)}
    counts = Counter(seen)
    return max(counts, key=lambda v: (counts[v], last[v]))


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [e for e in value if isinstance(e, Mapping)] if isinstance(value, list) else []


def signature(context: Mapping[str, Any] | None, host: str | None) -> dict[str, str | None]:
    """`request`: "POST /api/orders 500", `error`: "TypeError: x is undefined". None for what the session lacks."""
    context = context or {}
    return {
        "request": _most_common(_request(e, host) for e in _entries(context.get("failedRequests"))),
        "error": _most_common(
            normalise_error(e.get("message"))
            for e in _entries(context.get("consoleErrors"))
            if e.get("level") == "error"
        ),
    }


def issue_id(project_id: str, page: str | None, sig: Mapping[str, str | None]) -> str:
    raw = "\n".join(
        ("v1", project_id, page or "", sig.get("request") or "", sig.get("error") or "")
    )
    return "iss_" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def title(page: str | None, sig: Mapping[str, str | None]) -> str:
    """What an issue is called: its error, else its failed request, else just where it happened."""
    where = f" on {page}" if page else ""
    if error := sig.get("error"):
        return f"{error[:90]}{where}"
    if request := sig.get("request"):
        if found := _REQUEST.fullmatch(request):
            method, target, outcome = found.groups()
            return f"{method} {target} failed ({outcome}){where}"
    return f"Problem reported{where}"
