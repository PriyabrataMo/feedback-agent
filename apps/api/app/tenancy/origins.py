"""
Origins in one normal form, so the dashboard that stores a project's allowed origins and the data plane
that checks a request against them cannot disagree about which site is which.

An origin is `scheme://host[:port]`. Its normal form: the scheme `http` or `https` in lower case; the host
in lower case; the port left out when it is the scheme's default (80 or 443); and nothing after it but, on
input, one meaningless trailing slash. Whatever cannot be put in that form (a path, query or fragment,
credentials, a wildcard, a bracketed IPv6 address, a trailing dot, a character outside ASCII, the literal
`null`) has no normal form and matches nothing: `normalize_origin` returns None for it.

Only ASCII is accepted, so an internationalised name is written the way a browser sends it, in its `xn--`
(punycode) spelling. Converting Unicode here would mean agreeing with every browser on how, and the
standard library only knows the old rules (IDNA 2003): it turns `straße.de` into `strasse.de`, a different
site, where browsers keep `xn--strae-oqa.de`. The dashboard converts in the admin's browser, which does it
the way visitors' browsers do (`new URL(...).host`).

- The dashboard writes `allowed_origins` through `check_allowed_origins`, which refuses what does not
  normalise rather than guessing what the admin meant.
- The data plane compares each request's `Origin` header with `origin_allowed`. The CORS preflight asks
  the database the same question by exact value, so both answers agree for every stored entry.

`Origin` is a browser control, not authentication: any script can send any value. It stops another site's
visitors from using a pilot's key from their own browsers; scripts are held back by quotas and by
revoking the key (docs/sdk-api.md).
"""

import ipaddress
import re
from collections.abc import Collection
from typing import Final

from .errors import Invalid
from .limits import MAX_ALLOWED_ORIGINS, MAX_ORIGIN_LENGTH

# scheme://host[:port], then at most one slash, and nothing else. `fullmatch`, never `$`, because `$` also
# accepts a trailing newline; `[A-Za-z]` and `[0-9]`, never `\w` or `\d`, because those match the letters
# and digits of other scripts. The host class admits only what a host is made of; `_host_form` decides
# which of those spellings are hosts.
_SHAPE: Final = re.compile(
    r"(?P<scheme>[A-Za-z]+)://(?P<host>[A-Za-z0-9_.-]+)(?::(?P<port>[1-9][0-9]{0,4}))?/?"
)
_DEFAULT_PORTS: Final = {"http": 80, "https": 443}
_MAX_PORT: Final = 65_535
# Normalising drops at most a default port and a slash (`:443/`), so no input longer than this can come
# out under the cap. Checking first matters because the CORS preflight is public: without it a header of
# many short labels costs a regex per label, on the event loop, for anyone who cares to send one.
_MAX_INPUT_CHARS: Final = MAX_ORIGIN_LENGTH + len(":443/")
# A DNS label (underscores too: browsers load pages from them): 1 to 63 characters, no leading or
# trailing hyphen.
_LABEL: Final = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?")
_ACE_PREFIX: Final = "xn--"


def _is_punycode(label: str) -> bool:
    """
    An `xn--` label that is punycode (RFC 3492): it decodes, to a name with something outside ASCII in it
    (anything else is no internationalised label), and encodes back to the same letters (otherwise two
    spellings would name one label). The standard library's `idna` codec is not used for this: it also
    re-encodes with IDNA 2003 rules, so it refuses the spelling browsers send for `straße.de`. This checks
    the spelling, not whether IDNA allows the name it spells: an entry no browser could produce simply
    never matches anything.
    """
    body = label.removeprefix(_ACE_PREFIX)
    try:
        decoded = body.encode("ascii").decode("punycode")
    except UnicodeError:
        return False
    return not decoded.isascii() and decoded.encode("punycode").decode("ascii") == body


def _host_form(host: str) -> str | None:
    host = host.lower()
    labels = host.split(".")
    if not all(_LABEL.fullmatch(label) for label in labels):
        return None
    if any(label.startswith(_ACE_PREFIX) and not _is_punycode(label) for label in labels):
        return None
    if labels[-1].isdigit():
        # To a browser a name that ends in a number is an IPv4 address; we keep only a dotted quad, which
        # `IPv4Address` accepts in one spelling only (it refuses leading zeros), so `host` is already it.
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            return None
    return host


def normalize_origin(value: object) -> str | None:
    """The normal form of an origin (a request's `Origin` header, or what an admin typed), or None."""
    if not isinstance(value, str) or len(value) > _MAX_INPUT_CHARS:
        return None
    shape = _SHAPE.fullmatch(value)
    if shape is None:
        return None
    scheme = shape["scheme"].lower()
    default_port = _DEFAULT_PORTS.get(scheme)
    host = _host_form(shape["host"])
    if default_port is None or host is None:
        return None
    origin = f"{scheme}://{host}"
    if shape["port"] is not None:
        port = int(shape["port"])
        if port > _MAX_PORT:
            return None
        if port != default_port:
            origin += f":{port}"
    # The whole origin is capped, which is stricter than DNS's 253 characters for the host alone.
    return origin if len(origin) <= MAX_ORIGIN_LENGTH else None


def origin_allowed(origin: object, allowed: Collection[str]) -> bool:
    """
    Whether a request's `Origin` header names one of a project's allowed origins. `allowed` holds normal
    forms, as `check_allowed_origins` produces them; an entry in any other form never matches, which is
    also what the preflight's exact-value query does.
    """
    # A bare string would be searched as text, not read as a list of origins.
    if isinstance(allowed, str):
        return False
    normal = normalize_origin(origin)
    return normal is not None and normal in allowed


def check_allowed_origins(value: object) -> list[str]:
    """
    A dashboard request's list of origins, validated: a list in which every entry normalises. Returns the
    normal forms in the order given, repeats dropped, or raises Invalid. An empty list is valid: no page
    may use the project's keys until one is added.
    """
    if not isinstance(value, list):
        raise Invalid("invalid_origins")
    chosen: dict[str, None] = {}
    for entry in value:
        normal = normalize_origin(entry)
        if normal is None:
            raise Invalid("invalid_origins")
        chosen[normal] = None
        if len(chosen) > MAX_ALLOWED_ORIGINS:
            raise Invalid("invalid_origins")
    return list(chosen)
