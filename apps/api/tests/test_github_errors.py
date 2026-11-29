"""
How a GitHub refusal is classified: a permission, a missing repository or a rejected issue is final (the delivery
fails at once, in words a person can act on); a rate limit is tried again when GitHub says.
"""

import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from tenancy_kit import ManualClock, World
from test_integrations import _connection, _deliveries, _destination, _ended_session, public

from app.integrations import github
from app.integrations.worker import DeliveryWorker
from app.state import Services
from app.tenancy.scope import OrgScope
from app.tickets import TicketDraft, TicketError

ISSUES = "https://api.github.com/repos/acme/shop/issues"
# Every GitHub answer carries the primary limit's headers, a refusal too.
LIMIT_HEADERS = {"x-ratelimit-remaining": "4999", "x-ratelimit-reset": str(int(time.time()) + 3600)}


DRAFT = TicketDraft(
    project_id="prj_1",
    session_id="ses_1",
    idempotency_key="k",
    title="Pay does nothing",
    body_markdown="body",
    summary="",
    repro_steps=[],
    severity="medium",
    area="",
    page_url="",
    recording_url="",
    source="fallback",
)


async def _create(response: httpx.Response) -> TicketError:
    with respx.mock:
        respx.post(ISSUES).mock(return_value=response)
        async with httpx.AsyncClient() as client:
            sink = github.GitHubSink(client, "token", "acme/shop", [])
            with pytest.raises(TicketError) as raised:
                await sink.create(
                    DRAFT, delivery_id="dlv_1", since=datetime.now(UTC), look_first=False
                )
    return raised.value


@pytest.mark.parametrize(
    ("status", "body", "words", "auth"),
    [
        (
            403,
            {"message": "Resource not accessible by personal access token"},
            "The token can't create issues in acme/shop. Give it Issues: Read and write.",
            False,
        ),
        (
            404,
            {"message": "Not Found"},
            "Repository acme/shop not found or not visible to this token",
            False,
        ),
        (401, {"message": "Bad credentials"}, "GitHub refused the token", True),
        (
            422,
            {"message": "Validation Failed", "errors": [{"field": "labels"}]},
            "GitHub refused the issue",
            False,
        ),
    ],
)
async def test_a_refusal_that_is_not_a_rate_limit_is_final_and_says_what_to_do(
    status: int, body: dict, words: str, auth: bool
) -> None:
    error = await _create(httpx.Response(status, json=body, headers=LIMIT_HEADERS))
    assert error.final and not error.retryable
    assert error.retry_after is None  # x-ratelimit-reset is not a wait for a refusal
    assert words in error.message and f"HTTP {status}" in error.message
    assert error.auth is auth and error.status == status


@pytest.mark.parametrize(
    ("headers", "body", "wait"),
    [
        (
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": None},
            {"message": "API rate limit"},
            120,
        ),
        ({"retry-after": "30"}, {"message": "You have exceeded a secondary rate limit"}, 30),
        ({}, {"message": "You have exceeded a secondary rate limit. Please wait."}, None),
    ],
)
async def test_a_rate_limited_403_is_tried_again_when_github_says(
    headers: dict, body: dict, wait: int | None
) -> None:
    if "x-ratelimit-reset" in headers:
        headers = {**headers, "x-ratelimit-reset": str(int(time.time()) + 120)}
    error = await _create(httpx.Response(403, json=body, headers=headers))
    assert error.retryable and not error.final
    if wait is None:
        assert error.retry_after is None
    else:
        assert error.retry_after == pytest.approx(wait, abs=2)


async def test_a_429_and_a_5xx_are_tried_again() -> None:
    assert (await _create(httpx.Response(429, headers={"retry-after": "5"}))).retry_after == 5
    error = await _create(httpx.Response(502, headers=LIMIT_HEADERS))
    assert error.retryable and error.retry_after is None


async def _deliver(services: Services, world: World, response: httpx.Response) -> dict:
    conn = await _connection(services, world, "github")
    await _destination(services, world, "github", conn, repo="acme/shop", labels=[])
    await _ended_session(services, world)
    with respx.mock(assert_all_called=False) as mock:
        mock.get(ISSUES).respond(200, json=[])
        mock.post(ISSUES).mock(return_value=response)
        async with httpx.AsyncClient() as client:
            worker = DeliveryWorker(services, client=client, owner="w1", resolve=public)
            assert await worker.run_once()
    [row] = await _deliveries(world, kind="github")
    row["connection"] = (
        await services.mongo.org(OrgScope(world.a.org_id))
        .coll("connections")
        .find_one({"_id": conn["_id"]})
    )
    return row


async def test_a_token_without_issue_write_fails_the_delivery_at_once(
    services: Services, world: World
) -> None:
    """The prod report: a fine-grained token without Issues write was put back for an hour, 1 of 12 tries."""
    row = await _deliver(
        services,
        world,
        httpx.Response(403, json={"message": "Resource not accessible"}, headers=LIMIT_HEADERS),
    )
    assert row["status"] == "dead" and row["attempts"] == 1
    assert row["last_code"] == 403
    assert "Give it Issues: Read and write." in row["last_error"]
    assert row["connection"]["status"] == "active"  # the token works; it lacks a permission


async def test_a_refused_token_fails_at_once_and_the_connection_needs_attention(
    services: Services, world: World
) -> None:
    row = await _deliver(services, world, httpx.Response(401, json={"message": "Bad credentials"}))
    assert row["status"] == "dead" and row["attempts"] == 1
    assert row["connection"]["status"] == "error"


async def test_a_rate_limited_delivery_waits_as_long_as_github_says(
    services: Services, world: World, clock: ManualClock
) -> None:
    row = await _deliver(
        services,
        world,
        httpx.Response(
            403, json={"message": "secondary rate limit"}, headers={"retry-after": "90"}
        ),
    )
    assert row["status"] == "pending" and row["attempts"] == 1
    assert row["next_attempt_at"] - clock.now() == timedelta(seconds=90)


async def test_linear_credentials_it_refuses_fail_the_delivery_at_once(
    services: Services, world: World
) -> None:
    conn = await _connection(services, world, "linear")
    await _destination(services, world, "linear", conn, team_id="team-1")
    await _ended_session(services, world)
    with respx.mock:
        respx.post("https://api.linear.app/graphql").respond(401, json={"errors": []})
        async with httpx.AsyncClient() as client:
            worker = DeliveryWorker(services, client=client, owner="w1", resolve=public)
            assert await worker.run_once()
    [row] = await _deliveries(world, kind="linear")
    assert row["status"] == "dead" and row["attempts"] == 1
    assert "Reconnect Linear" in row["last_error"]
    stored = (
        await services.mongo.org(OrgScope(world.a.org_id))
        .coll("connections")
        .find_one({"_id": conn["_id"]})
    )
    assert stored["status"] == "error"
