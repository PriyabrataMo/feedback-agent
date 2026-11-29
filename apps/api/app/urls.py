"""Privacy mask for the page URLs we store: the server half of the SDK's maskUrl (packages/sdk/src/nav.ts)."""

import re
from urllib.parse import urlsplit

from .privacy import redact_card_numbers

_ROUTE_HASH = re.compile(r"^!?/")


def mask_url(value: object, max_len: int = 2048) -> str:
    """
    Origin and path only. Query strings (tokens, emails, search terms) and credentials in the authority
    are dropped, and so is the fragment unless it is a route-like hash (`#/settings`, `#!/a/b`) as used
    by hash routers, which is kept minus any `?query` inside it. Card numbers anywhere in what is kept
    become [REDACTED]. The SDK applies the same rule; it runs again here because the client is untrusted.
    Non-http(s) schemes and anything with whitespace or control characters become "". A relative
    reference keeps just its path.
    """
    text = value.strip() if isinstance(value, str) else ""
    if not text or any(c.isspace() or ord(c) < 32 for c in text):
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme not in ("", "http", "https"):
        return ""
    host = parts.netloc.rpartition("@")[2]
    origin = f"{parts.scheme}://{host}" if parts.scheme and host else ""
    # Without an origin, the path must not start with "//", or it would read as a link to another host.
    out = origin + (parts.path if origin else re.sub(r"^/{2,}", "/", parts.path))
    if _ROUTE_HASH.match(parts.fragment):
        out += "#" + parts.fragment.split("?", 1)[0]
    # Redact before cutting, so a cut can never leave the start of a card number behind.
    return redact_card_numbers(out)[:max_len]
