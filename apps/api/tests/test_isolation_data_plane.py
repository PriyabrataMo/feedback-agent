"""
The widget's data plane never crosses tenants: org A's key, from org A's own site, cannot start, feed, upload to,
call through or end a session of org B's, and the answer is the one a session id that does not exist gets.

The app is the real one (`create_app`) with the test database, as in test_platform_bridge.py; its data plane
blocks by design, hence the marker.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, api_client, sdk_headers
from tenancy_kit import World

from app.main import create_app
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

pytestmark = pytest.mark.blocking_data_plane

NOBODY = "ses_00000000deadbeef"

# Every data-plane call that names a session, with a body it would accept.
CALLS: list[tuple[str, dict[str, Any]]] = [
    ("realtime", {"sdp": "v=0\r\n"}),
    ("upload-url", {"seq": 0, "size": 10, "kind": "replay"}),
    ("events", {"seq": 0, "events": [{"type": 4}]}),
    ("end", {"transcript": [{"role": "user", "text": "planted by alpha", "at": 1}]}),
]


@pytest_asyncio.fixture
async def client(
    services: Services, realtime: ScriptedRealtime
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    async with api_client(app) as http:
        yield http


async def test_a_key_of_one_org_never_reaches_a_session_of_another(
    client: httpx.AsyncClient, world: World
) -> None:
    a, b = world.a, world.b
    active_b = b.session_ids[0]  # bravo's active session
    before = await world.raw["sessions"].find({"org_id": b.org_id}).to_list(None)
    for key, origin in ((a.public_key, a.origin), (a.public_key2, a.origin2)):
        headers = sdk_headers(key, origin=origin)
        for path, body in CALLS:
            theirs = await client.post(
                f"/api/v1/sessions/{active_b}/{path}", json=body, headers=headers
            )
            nobody = await client.post(
                f"/api/v1/sessions/{NOBODY}/{path}", json=body, headers=headers
            )
            assert (theirs.status_code, theirs.json()) == (nobody.status_code, nobody.json()), path
            assert theirs.status_code == 404 and theirs.json() == {"error": "not_found"}, path
    # And B's key from A's site is refused before any session is looked at.
    crossed = await client.post(
        f"/api/v1/sessions/{active_b}/events",
        json={"seq": 0, "events": [{"type": 4}]},
        headers=sdk_headers(b.public_key, origin=a.origin),
    )
    assert crossed.status_code == 403 and crossed.json() == {"error": "origin_not_allowed"}
    assert await world.raw["sessions"].find({"org_id": b.org_id}).to_list(None) == before
    assert await world.raw["deliveries"].count_documents({}) == 0


async def test_a_session_of_another_project_in_the_same_org_is_as_absent(
    client: httpx.AsyncClient, world: World
) -> None:
    """Projects are walls too: project 2's key cannot touch project 1's session."""
    a = world.a
    before = await world.raw["sessions"].find_one({"_id": a.session_ids[0]})
    headers = sdk_headers(a.public_key2, origin=a.origin2)
    for path, body in CALLS:
        answer = await client.post(
            f"/api/v1/sessions/{a.session_ids[0]}/{path}", json=body, headers=headers
        )
        assert answer.status_code == 404 and answer.json() == {"error": "not_found"}, path
    assert await world.raw["sessions"].find_one({"_id": a.session_ids[0]}) == before
