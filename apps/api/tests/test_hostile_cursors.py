"""
A forged cursor on every paged list is a 422 `invalid_cursor`, never a 500: including a well-formed date whose
offset carries it past the years Python can hold once it is turned into UTC.
"""

import base64
import json
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World

from app.state import Services


def _cursor(stamp: str, row_id: str = "ses_x") -> str:
    raw = json.dumps([stamp, row_id]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


@pytest.mark.parametrize(
    "stamp",
    ["9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59.999999-00:01"],
)
@pytest.mark.parametrize(
    "path",
    [
        "/sessions",
        "/audit",
        "/projects/{project}/integrations/deliveries",
    ],
)
async def test_a_cursor_whose_date_overflows_in_utc_is_invalid_not_a_crash(
    client: httpx.AsyncClient, world: World, stamp: str, path: str
):
    url = f"/api/v1/orgs/{world.a.org_id}{path.format(project=world.a.project_id)}"
    answer = await client.get(url, params={"cursor": _cursor(stamp)}, headers=bearer(world.a.token))
    assert_error(answer, 422, "invalid_cursor")
