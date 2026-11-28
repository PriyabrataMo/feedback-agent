"""
Requests to URLs a customer typed in. The host is resolved first, and the request goes out only if every
address is public. It is then sent to that vetted address (Host and TLS SNI keep the name, so the
certificate is still checked against it), which defeats DNS rebinding. Redirects are never followed;
timeouts and a response-size cap bound what one endpoint can cost us.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

MAX_URL = 2048
MAX_RESPONSE_BYTES = 64 * 1024
TOTAL_TIMEOUT = 10.0
TIMEOUT = httpx.Timeout(TOTAL_TIMEOUT, connect=5.0)

type Resolver = Callable[[str, int], Awaitable[list[str]]]
type Address = ipaddress.IPv4Address | ipaddress.IPv6Address


class UnsafeUrl(ValueError):
    """`reason` is a short code safe to show: bad_url, https_required, unresolvable, private_address."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Answer:
    status: int
    headers: httpx.Headers
    body: bytes


def check_url(url: object, *, production: bool) -> str:
    """The URL if it is one we may ever call: http(s), a host, no credentials; https in production."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise UnsafeUrl("bad_url")
    try:
        parts = urlsplit(url.strip())
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        raise UnsafeUrl("bad_url") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise UnsafeUrl("bad_url")
    if production and parts.scheme != "https":
        raise UnsafeUrl("https_required")
    return urlunsplit(parts._replace(fragment=""))


def is_public(ip: Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global is False for private, loopback, link-local, CGNAT (100.64/10), reserved and unspecified.
    return ip.is_global and not ip.is_multicast


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def vetted_address(
    host: str, port: int, *, allow_private: bool, resolve: Resolver
) -> Address:
    try:
        literal: Address | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    else:
        try:
            addresses = [ipaddress.ip_address(a.split("%")[0]) for a in await resolve(host, port)]
        except (OSError, ValueError):
            raise UnsafeUrl("unresolvable") from None
    if not addresses:
        raise UnsafeUrl("unresolvable")
    if not allow_private and not all(is_public(a) for a in addresses):
        raise UnsafeUrl("private_address")
    return addresses[0]


async def _vetted_request(
    url: str, *, production: bool, resolve: Resolver
) -> tuple[str, dict[str, str], dict[str, str]]:
    """
    Where to send a request for `url`: the vetted address in place of the name, the Host header that keeps the
    name, and the TLS server name (so the certificate is still checked against the name, not the address).
    Raises UnsafeUrl before anything connects.
    """
    parts = urlsplit(check_url(url, production=production))
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    ip = await vetted_address(host, port, allow_private=not production, resolve=resolve)
    netloc = f"[{ip}]" if ip.version == 6 else str(ip)
    target = urlunsplit((parts.scheme, f"{netloc}:{port}", parts.path or "/", parts.query, ""))
    host_header = host if parts.port is None else f"{host}:{parts.port}"
    return (
        target,
        {"Host": host_header},
        {"sni_hostname": host} if parts.scheme == "https" else {},
    )


async def _read(response: httpx.Response, limit: int) -> Answer:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk[: limit - len(body)])
        if len(body) >= limit:
            break
    return Answer(response.status_code, response.headers, bytes(body))


async def safe_post(
    client: httpx.AsyncClient,
    url: str,
    *,
    content: bytes,
    headers: dict[str, str],
    production: bool,
    resolve: Resolver = system_resolver,
) -> Answer:
    """POST to a customer URL. Raises UnsafeUrl before connecting, httpx errors after."""
    target, host, extensions = await _vetted_request(url, production=production, resolve=resolve)
    async with asyncio.timeout(TOTAL_TIMEOUT):
        async with client.stream(
            "POST",
            target,
            content=content,
            headers={**headers, **host},
            extensions=extensions,
            follow_redirects=False,
            timeout=TIMEOUT,
        ) as response:
            return await _read(response, MAX_RESPONSE_BYTES)


_REDIRECTS = (301, 302, 303, 307, 308)


async def safe_get(
    client: httpx.AsyncClient,
    url: str,
    *,
    production: bool,
    resolve: Resolver = system_resolver,
    max_bytes: int = MAX_RESPONSE_BYTES,
    hops: int = 3,
) -> tuple[str, Answer]:
    """
    GET a customer's page: the final URL and what it answered. A redirect is followed by hand, at most `hops` times,
    and each hop is vetted like the first (a page that redirects to an internal address is refused, not fetched).
    Raises UnsafeUrl before connecting, httpx errors after, and UnsafeUrl("bad_url") past `hops`.
    """
    for _ in range(hops + 1):
        target, host, extensions = await _vetted_request(
            url, production=production, resolve=resolve
        )
        async with asyncio.timeout(TOTAL_TIMEOUT):
            async with client.stream(
                "GET",
                target,
                headers={"Accept": "text/html,*/*;q=0.5", **host},
                extensions=extensions,
                follow_redirects=False,
                timeout=TIMEOUT,
            ) as response:
                where = response.headers.get("location")
                if response.status_code in _REDIRECTS and where:
                    url = urljoin(url, where)
                    continue
                return url, await _read(response, max_bytes)
    raise UnsafeUrl("bad_url")
