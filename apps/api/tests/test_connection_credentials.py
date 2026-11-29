"""
A Linear API key or a GitHub token pasted into the dashboard goes into an HTTP header as is, and a header holds
ASCII only: one with a non-ASCII character (an accented letter, a curly quote from a word processor, U+FFFD) made
httpx raise outside the provider error handling, a 500. No key or token either provider issues has a space or a
control character inside, and a newline inside is not a header the HTTP layer will send. Each is refused as
malformed, with the field's own code, before anything is sent.
"""

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World

from app.state import Services


@pytest_asyncio.fixture
async def outbound() -> list[httpx.Request]:
    return []


@pytest_asyncio.fixture
async def client(
    services: Services, outbound: list[httpx.Request]
) -> AsyncIterator[httpx.AsyncClient]:
    app = make_platform_app(services)

    def provider(request: httpx.Request) -> httpx.Response:
        outbound.append(request)
        return httpx.Response(401)

    app.state.ticket_http = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    async with api_client(app) as http:
        yield http


PROVIDERS = [
    ("linear/api-key", "apiKey", "lin_api_" + "x" * 40, "invalid_api_key"),
    ("github/pat", "token", "ghp_" + "x" * 36, "invalid_token"),
]


# Inside the key or token, where trimming cannot take them away: an accented letter, a curly quote, U+FFFD (what
# half a surrogate pair is mended to), a no-break space, a space, a tab, a newline, DEL and NUL.
ODD = ["\u00e9", "\u2019", "\ufffd", "\u00a0", " ", "\t", "\n", "\x7f", "\x00"]


@pytest.mark.parametrize(("route", "field", "good", "code"), PROVIDERS)
@pytest.mark.parametrize("odd", ODD, ids=ascii)
async def test_a_key_or_token_that_is_not_printable_ascii_is_refused_before_it_is_sent(
    client: httpx.AsyncClient,
    world: World,
    outbound: list[httpx.Request],
    route: str,
    field: str,
    good: str,
    code: str,
    odd: str,
) -> None:
    url = f"/api/v1/orgs/{world.a.org_id}/connections/{route}"
    pasted = good[:12] + odd + good[12:]
    answer = await client.post(url, json={field: pasted}, headers=bearer(world.a.token))
    assert_error(answer, 422, code)
    assert outbound == []  # the provider never saw it
    assert await world.raw["connections"].count_documents({"org_id": world.a.org_id}) == 0


@pytest.mark.parametrize(("route", "field", "good", "code"), PROVIDERS)
async def test_a_well_formed_key_or_token_still_reaches_the_provider(
    client: httpx.AsyncClient,
    world: World,
    outbound: list[httpx.Request],
    route: str,
    field: str,
    good: str,
    code: str,
) -> None:
    url = f"/api/v1/orgs/{world.a.org_id}/connections/{route}"
    answer = await client.post(url, json={field: f"  {good}\n"}, headers=bearer(world.a.token))
    assert_error(answer, 422, "provider_refused")  # the fake provider says 401
    assert len(outbound) == 1
    assert good in outbound[0].headers["authorization"]
