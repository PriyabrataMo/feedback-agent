"""
The guard on URLs a customer typed in (app/integrations/ssrf.py). test_integrations.py refuses the usual private
addresses by example; this covers the whole space.

An IPv6 address can carry an IPv4 one, and a connection to it can reach that IPv4 address: IPv4-mapped
(::ffff:a.b.c.d), NAT64's well-known prefix (64:ff9b::a.b.c.d, RFC 6052: a translator on the path forwards to
a.b.c.d, and AWS's NAT64 reaches addresses inside the VPC) and the deprecated IPv4-compatible form (::a.b.c.d).
Such an address is only as public as the IPv4 address it carries. A DNS64 resolver synthesizes the NAT64 form for
a name that has only an IPv4 address, so an internal name can come back as one.
"""

import ipaddress

import httpx
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from app.integrations.ssrf import (
    MAX_RESPONSE_BYTES,
    UnsafeUrl,
    check_url,
    is_public,
    safe_post,
    system_resolver,
    vetted_address,
)

IPv4 = ipaddress.IPv4Address
IPv6 = ipaddress.IPv6Address

FORMS = {
    "IPv4-mapped": lambda v4: IPv6(f"::ffff:{v4}"),
    "NAT64": lambda v4: IPv6(int(IPv6("64:ff9b::")) | int(v4)),
    "IPv4-compatible": lambda v4: IPv6(int(v4)),
}

private_v4 = st.ip_addresses(v=4).filter(lambda ip: not is_public(ip))
public_v4 = st.ip_addresses(v=4).filter(is_public)


@pytest.mark.parametrize("form", FORMS)
@given(v4=private_v4)
@example(v4=IPv4("169.254.169.254"))  # the cloud metadata service
@example(v4=IPv4("10.0.0.5"))
@example(v4=IPv4("127.0.0.1"))
def test_an_ipv6_address_carrying_a_private_ipv4_address_is_not_public(form: str, v4: IPv4) -> None:
    assert not is_public(FORMS[form](v4)), (form, str(FORMS[form](v4)))


@pytest.mark.parametrize("form", ["IPv4-mapped", "NAT64"])
@given(v4=public_v4)
@example(v4=IPv4("93.184.216.34"))
def test_an_ipv6_address_carrying_a_public_ipv4_address_is_still_public(
    form: str, v4: IPv4
) -> None:
    """A webhook behind NAT64 keeps working: only what is carried decides."""
    assert is_public(FORMS[form](v4))


@pytest.mark.parametrize(
    "answers",
    [
        ["64:ff9b::a9fe:a9fe"],  # DNS64 for a name pointed at the metadata service
        ["2606:4700:4700::1111", "64:ff9b::a00:5"],  # one bad answer is enough
        ["::7f00:1"],
    ],
)
async def test_a_name_that_resolves_to_an_ipv6_form_of_a_private_address_is_refused(
    answers: list[str],
) -> None:
    async def resolve(_host: str, _port: int) -> list[str]:
        return answers

    with pytest.raises(UnsafeUrl) as refused:
        await vetted_address("hooks.example", 443, allow_private=False, resolve=resolve)
    assert refused.value.reason == "private_address"


@pytest.mark.parametrize("host", ["64:ff9b::a9fe:a9fe", "64:ff9b::7f00:1", "::a00:1"])
async def test_a_literal_ipv6_form_of_a_private_address_is_refused_before_connecting(
    host: str,
) -> None:
    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"connected to {request.url}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(never))
    with pytest.raises(UnsafeUrl) as refused:
        await safe_post(client, f"https://[{host}]/in", content=b"{}", headers={}, production=True)
    assert refused.value.reason == "private_address"


# --- the rest of the guard --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url", ["https://hooks.example:99999/in", "https://hooks.example:port/in", "https://[::1/in"]
)
def test_a_url_with_a_bad_port_or_host_is_a_bad_url(url: str) -> None:
    with pytest.raises(UnsafeUrl) as refused:
        check_url(url, production=True)
    assert refused.value.reason == "bad_url"


@pytest.mark.parametrize(
    "resolver",
    ["fails", "answers nothing", "answers junk"],
)
async def test_a_name_that_does_not_resolve_cleanly_is_unresolvable(resolver: str) -> None:
    async def resolve(_host: str, _port: int) -> list[str]:
        if resolver == "fails":
            raise OSError("Name or service not known")
        return [] if resolver == "answers nothing" else ["not-an-address"]

    with pytest.raises(UnsafeUrl) as refused:
        await vetted_address("hooks.example", 443, allow_private=False, resolve=resolve)
    assert refused.value.reason == "unresolvable"


async def test_the_system_resolver_answers_with_address_strings() -> None:
    assert await system_resolver("127.0.0.1", 443) == ["127.0.0.1"]  # numeric: no DNS query


async def _public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


async def test_a_response_is_read_only_up_to_the_cap() -> None:
    pulled = 0

    async def endless():
        nonlocal pulled
        for _ in range(100):
            pulled += 1
            yield b"x" * 10_240

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=endless()))
    )
    answer = await safe_post(
        client,
        "https://hooks.example/in",
        content=b"{}",
        headers={},
        production=True,
        resolve=_public,
    )
    assert answer.status == 200 and len(answer.body) == MAX_RESPONSE_BYTES
    assert pulled <= MAX_RESPONSE_BYTES // 10_240 + 1  # reading stopped at the cap


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://[2606:4700:4700::1111]/in", "[2606:4700:4700::1111]"),
        ("https://[2606:4700:4700::1111]:8443/in", "[2606:4700:4700::1111]:8443"),
        ("https://93.184.216.34/in", "93.184.216.34"),
        ("https://hooks.example:8443/in", "hooks.example:8443"),
    ],
)
async def test_the_host_header_names_the_host_the_url_gave(url: str, host: str) -> None:
    """An IPv6 literal is written in brackets in a Host header (RFC 9110, 7.2), as in the URL."""
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    await safe_post(client, url, content=b"{}", headers={}, production=True, resolve=_public)
    (sent,) = seen
    assert sent.headers["host"] == host
