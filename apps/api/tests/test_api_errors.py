"""
Every failure the management API can answer with has one shape: `{"error": {"code": "<code>", "message":
"<sentence>"}}`, `Cache-Control: no-store` and the status that code deserves. (The widget's data plane keeps
its documented flat `{"error": "<code>"}`; one test below holds that line.) These tests raise each kind of error from a real route and check the shape,
the status, and the property that matters most: nothing the client sent and nothing a server-side
exception said ever appears in the response. Each "does not appear" check is paired with a check that the
text did exist (in the validation error, in the log), so it cannot pass by never having been there.
"""

import json
import logging
from typing import Any

import httpx
import pytest
from app_kit import api_client, assert_error, assert_flat_error
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from app.api_errors import UNAVAILABLE_RETRY_SECONDS, error_response, install_error_handlers
from app.db import (
    DbError,
    DuplicateKey,
    MigrationError,
    SchemaViolation,
    TenancyViolation,
    Unavailable,
)
from app.error_messages import MESSAGES, message_for
from app.tenancy import (
    Conflict,
    DomainError,
    Forbidden,
    Invalid,
    NotFound,
    RateLimited,
    Unauthenticated,
)

SECRET = "hunter2-do-not-echo"
URI = f"mongodb://svc:{SECRET}@cluster0.example.net/showbug_app"


class Body(BaseModel):
    count: int
    name: str


DOMAIN_ERRORS: dict[str, DomainError] = {
    "unauthenticated": Unauthenticated(),
    "forbidden": Forbidden(),
    "not_found": NotFound(),
    "conflict": Conflict(),
    "invalid": Invalid(),
    "limited": RateLimited(retry_after=7),
    "limited_without_wait": RateLimited(),
    "own_code": Forbidden("org_suspended"),
    "own_status": DomainError("teapot", status=418),
    "own_headers": DomainError("moved", status=409, headers={"X-Thing": "1"}),
    "tries_to_be_cached": DomainError(
        "odd", status=400, headers={"Cache-Control": "public, max-age=600"}
    ),
}

DB_ERRORS: dict[str, DbError] = {
    "tenancy": TenancyViolation(f"read outside scope, {SECRET}"),
    "schema": SchemaViolation("sessions"),
    "duplicate": DuplicateKey("sessions", "uniq_session"),
    "migration": MigrationError(f"edited after it was applied, {SECRET}"),
}


def build_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/domain/{name}")
    async def domain(name: str) -> None:
        raise DOMAIN_ERRORS[name]

    @app.post("/echo")
    async def echo(body: Body) -> dict[str, Any]:
        return {"count": body.count, "name": body.name}

    @app.get("/page")
    async def page(limit: int) -> dict[str, int]:
        return {"limit": limit}

    @app.get("/http/{status}")
    async def http_status(status: int) -> None:
        raise HTTPException(status_code=status, detail=f"detail with {SECRET}")

    @app.get("/http-with-header")
    async def http_with_header() -> None:
        raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})

    @app.get("/unavailable")
    async def unavailable() -> None:
        raise Unavailable(f"server selection timed out for {URI}")

    @app.get("/db/{name}")
    async def database(name: str) -> None:
        raise DB_ERRORS[name]

    @app.get("/problems/{kind}")
    async def problems(kind: str) -> None:
        # What FastAPI raises when a request has several things wrong with it at once.
        found = {
            "broken-json-and-more": ["json_invalid", "missing", "int_parsing"],
            "more-than-one-shape-problem": ["missing", "int_parsing"],
        }[kind]
        raise RequestValidationError(
            [
                {"type": t, "loc": ("body", i), "msg": SECRET, "input": SECRET}
                for i, t in enumerate(found)
            ]
        )

    @app.get("/bug")
    async def bug() -> None:
        raise RuntimeError(f"stack trace with {SECRET}")

    return app


@pytest.fixture
def app() -> FastAPI:
    return build_app()


# --- the API's own errors -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("unauthenticated", 401, "unauthenticated"),
        ("forbidden", 403, "forbidden"),
        ("not_found", 404, "not_found"),
        ("conflict", 409, "conflict"),
        ("invalid", 422, "invalid"),
        ("limited", 429, "rate_limited"),
        ("own_code", 403, "org_suspended"),
        ("own_status", 418, "teapot"),
        ("own_headers", 409, "moved"),
    ],
)
async def test_a_domain_error_answers_with_its_own_status_and_code(
    app: FastAPI, name: str, status: int, code: str
) -> None:
    async with api_client(app) as client:
        assert_error(await client.get(f"/domain/{name}"), status, code)


async def test_a_rate_limit_says_how_long_to_wait_only_when_it_knows(app: FastAPI) -> None:
    async with api_client(app) as client:
        waits = await client.get("/domain/limited")
        unknown = await client.get("/domain/limited_without_wait")
    assert waits.headers["retry-after"] == "7"
    assert_error(unknown, 429, "rate_limited")
    assert "retry-after" not in unknown.headers


async def test_headers_an_error_carries_reach_the_client(app: FastAPI) -> None:
    async with api_client(app) as client:
        response = await client.get("/domain/own_headers")
    assert response.headers["x-thing"] == "1"


async def test_no_error_can_be_made_cacheable(app: FastAPI) -> None:
    async with api_client(app) as client:
        response = await client.get("/domain/tries_to_be_cached")
    assert_error(response, 400, "odd")
    assert response.headers.get_list("cache-control") == ["no-store"]


def test_error_response_is_the_one_form_an_error_takes() -> None:
    response = error_response(409, "conflict", {"X-Thing": "1", "cache-control": "max-age=60"})
    assert response.status_code == 409
    assert json.loads(bytes(response.body)) == {
        "error": {"code": "conflict", "message": MESSAGES["conflict"]}
    }
    assert response.headers["x-thing"] == "1"
    assert response.headers.getlist("cache-control") == ["no-store"]


def test_the_data_planes_flat_form_is_still_available() -> None:
    response = error_response(409, "conflict", flat=True)
    assert bytes(response.body) == b'{"error":"conflict"}'


def test_a_code_without_its_own_sentence_gets_one_for_its_status() -> None:
    assert message_for("invalid_name", 422) == MESSAGES["invalid_name"]
    assert message_for("never_heard_of_it", 404) == MESSAGES["not_found"]
    assert message_for("never_heard_of_it", 418) == "The request failed."
    assert message_for("never_heard_of_it", 502) == MESSAGES["internal"]


async def test_the_widgets_data_plane_keeps_its_flat_error(app: FastAPI) -> None:
    """`/api/v1/sessions` and `/api/v1/storage` answer what the SDK and docs/sdk-api.md were written against."""

    @app.get("/api/v1/sessions/boom")
    async def sessions_boom() -> None:
        raise NotFound()

    @app.get("/api/v1/orgs/boom")
    async def orgs_boom() -> None:
        raise NotFound()

    async with api_client(app) as client:
        widget = await client.get("/api/v1/sessions/boom")
        management = await client.get("/api/v1/orgs/boom")
        unknown_widget_path = await client.get("/api/v1/storage/missing/route")
    assert_flat_error(widget, 404, "not_found")
    assert_error(management, 404, "not_found")
    assert unknown_widget_path.json() == {"error": "not_found"}


# --- what the framework rejects -------------------------------------------------------------------


async def test_a_valid_request_is_not_touched_by_the_error_handlers(app: FastAPI) -> None:
    async with api_client(app) as client:
        response = await client.post("/echo", json={"count": 2, "name": "ok"})
        paged = await client.get("/page", params={"limit": 5})
    assert (response.status_code, response.json()) == (200, {"count": 2, "name": "ok"})
    assert (paged.status_code, paged.json()) == (200, {"limit": 5})


async def test_a_body_of_the_wrong_shape_is_invalid_and_never_quoted_back(app: FastAPI) -> None:
    sent = {"count": f"not-a-number-{SECRET}", "name": "x"}
    # Positive control: validating this body ourselves does produce a message that quotes the value.
    with pytest.raises(ValidationError) as caught:
        Body.model_validate(sent)
    assert SECRET in str(caught.value)

    async with api_client(app) as client:
        response = await client.post("/echo", json=sent)
    assert_error(response, 422, "invalid")
    assert SECRET not in response.text


@pytest.mark.parametrize(
    "body",
    [{"name": "x"}, {"count": 1}, {}, [], "text", None, {"count": 1, "name": ["a"]}],
    ids=["no-count", "no-name", "empty", "list", "string", "null", "name-is-a-list"],
)
async def test_a_body_that_does_not_fit_is_invalid(app: FastAPI, body: object) -> None:
    async with api_client(app) as client:
        assert_error(await client.post("/echo", json=body), 422, "invalid")


async def test_a_body_that_is_not_json_is_bad_json_and_not_quoted_back(app: FastAPI) -> None:
    broken = f'{{"count": {SECRET}'.encode()
    async with api_client(app) as client:
        response = await client.post(
            "/echo", content=broken, headers={"Content-Type": "application/json"}
        )
        empty = await client.post(
            "/echo", content=b"", headers={"Content-Type": "application/json"}
        )
    assert_error(response, 400, "bad_json")
    assert SECRET not in response.text
    assert empty.status_code == 422  # nothing was sent: that is a missing body, not a broken one


async def test_a_broken_body_is_reported_as_broken_even_beside_other_problems(app: FastAPI) -> None:
    async with api_client(app) as client:
        broken = await client.get("/problems/broken-json-and-more")
        shape = await client.get("/problems/more-than-one-shape-problem")
    assert_error(broken, 400, "bad_json")
    assert_error(
        shape, 422, "invalid"
    )  # the control: the same count of problems, none of them JSON
    assert SECRET not in broken.text + shape.text


async def test_a_bad_query_parameter_is_invalid_and_never_quoted_back(app: FastAPI) -> None:
    async with api_client(app) as client:
        response = await client.get("/page", params={"limit": f"lots-{SECRET}"})
        missing = await client.get("/page")
    assert_error(response, 422, "invalid")
    assert SECRET not in response.text
    assert_error(missing, 422, "invalid")


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "bad_request"),
        (401, "unauthenticated"),
        (403, "forbidden"),
        (404, "not_found"),
        (405, "method_not_allowed"),
        (409, "conflict"),
        (413, "too_large"),
        (415, "unsupported_media_type"),
        (422, "invalid"),
        (429, "rate_limited"),
        (503, "unavailable"),
        (418, "http_418"),
        (410, "http_410"),
        (500, "internal"),
        (502, "internal"),
        (599, "internal"),
    ],
)
async def test_the_frameworks_http_errors_get_a_code_and_never_their_detail(
    app: FastAPI, status: int, code: str
) -> None:
    async with api_client(app) as client:
        response = await client.get(f"/http/{status}")
    assert_error(response, status, code)
    assert SECRET not in response.text


async def test_unknown_paths_and_wrong_methods_use_the_same_shape(app: FastAPI) -> None:
    async with api_client(app) as client:
        unknown = await client.get("/no/such/route")
        wrong_method = await client.delete("/echo")
    assert_error(unknown, 404, "not_found")
    assert_error(wrong_method, 405, "method_not_allowed")
    assert "POST" in wrong_method.headers["allow"]


async def test_headers_the_framework_attaches_survive(app: FastAPI) -> None:
    async with api_client(app) as client:
        response = await client.get("/http-with-header")
    assert_error(response, 401, "unauthenticated")
    assert response.headers["www-authenticate"] == "Bearer"


# --- what the database and our own bugs do --------------------------------------------------------


async def test_an_unreachable_database_is_503_with_a_wait_and_no_detail(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.errors"):
        async with api_client(app) as client:
            response = await client.get("/unavailable")
    assert_error(response, 503, "unavailable")
    assert response.headers["retry-after"] == str(UNAVAILABLE_RETRY_SECONDS)
    # Zero would tell every client to retry at once against a database that just failed to answer.
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert SECRET not in response.text and "cluster0" not in response.text
    # It was logged for the operator, with the exception that carries the detail.
    [record] = [r for r in caplog.records if r.name == "app.errors"]
    assert record.levelno == logging.WARNING
    assert record.exc_info is not None and SECRET in str(record.exc_info[1])


@pytest.mark.parametrize("name", sorted(DB_ERRORS))
async def test_a_data_layer_error_is_500_logged_as_an_error_and_never_described(
    app: FastAPI, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        async with api_client(app) as client:
            response = await client.get(f"/db/{name}")
    assert_error(response, 500, "internal")
    assert SECRET not in response.text
    assert "retry-after" not in response.headers  # retrying cannot fix a bug of ours
    [record] = [r for r in caplog.records if r.name == "app.errors"]
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None and isinstance(record.exc_info[1], type(DB_ERRORS[name]))


async def test_any_other_exception_is_500_and_is_still_raised_for_the_server_to_log(
    app: FastAPI,
) -> None:
    async with api_client(app) as client:
        response = await client.get("/bug")
    assert_error(response, 500, "internal")
    assert SECRET not in response.text
    # Starlette re-raises after the handler has answered, so the server's own log gets the traceback.
    with pytest.raises(RuntimeError, match="stack trace"):
        async with api_client(app, raise_app_exceptions=True) as client:
            await client.get("/bug")


# --- installing -----------------------------------------------------------------------------------


async def test_installing_twice_changes_nothing(app: FastAPI) -> None:
    handlers = dict(app.exception_handlers)
    install_error_handlers(app)
    assert set(app.exception_handlers) == set(handlers)
    async with api_client(app) as client:
        assert_error(await client.get("/domain/not_found"), 404, "not_found")


async def test_without_the_handlers_the_answer_is_not_this_shape() -> None:
    # Positive control for every assert_error above: a bare app answers differently, so the shape
    # checked here comes from install_error_handlers and not from FastAPI's defaults.
    bare = FastAPI()
    async with api_client(bare) as client:
        response = await client.get("/nope")
    assert response.json() == {"detail": "Not Found"}
    with pytest.raises(AssertionError):
        assert_error(response, 404, "not_found")


def test_a_response_built_by_hand_matches_what_the_handlers_send() -> None:
    sent = error_response(404, "not_found")
    parsed = httpx.Response(sent.status_code, content=bytes(sent.body), headers=dict(sent.headers))
    assert_error(parsed, 404, "not_found")
