"""
Logging (app/logs.py): one JSON line per request with its id, org, route template and latency, the same
formatter for the worker, and nothing in a line that could be a secret or personal data.
"""

import io
import json
import logging
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from app_kit import api_client, make_settings
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app import logs
from app.main import create_app

type Lines = Callable[[], list[dict[str, Any]]]


@pytest.fixture
def lines() -> Iterator[Lines]:
    """The JSON lines written to the access logger and to a `showbug.test` logger, parsed."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logs.JsonFormatter())
    watched = [logging.getLogger("showbug.access"), logging.getLogger("showbug.test")]
    for logger in watched:
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    try:
        yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    finally:
        for logger in watched:
            logger.removeHandler(handler)


def make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(logs.RequestLog)

    @app.get("/api/v1/orgs/{org_id}/sessions/{session_id}")
    async def one(org_id: str, session_id: str) -> dict[str, bool]:
        logs.bind(project="prj_1")  # what a data-plane route does once its key is checked
        logging.getLogger("showbug.test").info("inside the handler")
        return {"ok": True}

    @app.get("/healthz")
    async def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        return JSONResponse({"ok": False}, status_code=503)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("mongodb://admin:hunter2@cluster.example/db is down")

    return app


# --- one line per request -------------------------------------------------------------------------------


async def test_a_request_line_has_the_route_template_status_latency_and_ids(lines: Lines) -> None:
    async with api_client(make_app()) as http:
        response = await http.get("/api/v1/orgs/org_acme/sessions/ses_123")
    assert response.status_code == 200
    line = next(row for row in lines() if row["msg"] == "request")
    assert line["method"] == "GET"
    assert (
        line["route"] == "/api/v1/orgs/{org_id}/sessions/{session_id}"
    )  # the template, not the path
    assert line["status"] == 200 and line["level"] == "INFO"
    assert isinstance(line["ms"], float) and line["ms"] >= 0
    assert (line["org"], line["project"], line["session"]) == ("org_acme", "prj_1", "ses_123")
    assert line["request_id"] == response.headers["x-request-id"]


async def test_every_line_of_a_request_carries_its_request_id(lines: Lines) -> None:
    async with api_client(make_app()) as http:
        await http.get("/api/v1/orgs/org_acme/sessions/ses_123")
    inside = next(row for row in lines() if row["msg"] == "inside the handler")
    request = next(row for row in lines() if row["msg"] == "request")
    assert inside["request_id"] == request["request_id"]


async def test_a_well_formed_request_id_is_kept_and_a_malformed_one_is_replaced(
    lines: Lines,
) -> None:
    async with api_client(make_app()) as http:
        kept = await http.get("/healthz", headers={"X-Request-Id": "trace-1234.abcd"})
        # a header cannot hold a newline, but it can be too short, too long or hold other characters
        for bad in ("short", "x" * 65, 'a"b{c}d e f'):
            replaced = await http.get("/healthz", headers={"X-Request-Id": bad})
            assert replaced.headers["x-request-id"] != bad
            assert len(replaced.headers["x-request-id"]) == 16
    assert kept.headers["x-request-id"] == "trace-1234.abcd"


async def test_no_query_string_address_header_or_body_reaches_a_line(lines: Lines) -> None:
    async with api_client(make_app()) as http:
        await http.get(
            "/api/v1/orgs/org_acme/sessions/ses_123?sig=SIGNATURE&exp=1",
            headers={"Authorization": "Bearer dbt_" + "a" * 40, "User-Agent": "UA-STRING"},
        )
        await http.post("/nothing", content=b"BODY-TEXT")
    text = json.dumps(lines())
    for secret in ("SIGNATURE", "exp=1", "dbt_", "UA-STRING", "BODY-TEXT", "127.0.0.1", "/nothing"):
        assert secret not in text, secret


async def test_a_path_value_that_is_not_an_id_is_not_logged(lines: Lines) -> None:
    async with api_client(make_app()) as http:
        await http.get('/api/v1/orgs/"%20injected/sessions/ses_1')
    line = next(row for row in lines() if row["msg"] == "request")
    assert "org" not in line and "injected" not in json.dumps(line)


async def test_health_checks_are_silent_unless_they_fail(lines: Lines) -> None:
    async with api_client(make_app()) as http:
        await http.get("/healthz")
        await http.get("/readyz")
    rows = lines()
    assert [(row["route"], row["status"]) for row in rows] == [("/readyz", 503)]
    assert rows[0]["level"] == "ERROR"


async def test_a_request_no_route_took_is_counted_without_its_path(lines: Lines) -> None:
    async with api_client(make_app()) as http:
        await http.get("/wp-login.php")
    line = lines()[0]
    assert (line["route"], line["status"]) == (None, 404)
    assert "wp-login" not in json.dumps(line)


async def test_an_unhandled_error_is_logged_as_a_500_at_error_level(lines: Lines) -> None:
    async with api_client(make_app(), raise_app_exceptions=False) as http:
        response = await http.get("/boom")
    assert response.status_code == 500
    line = lines()[0]
    assert (line["status"], line["level"]) == (500, "ERROR")


# --- the formatter --------------------------------------------------------------------------------------


def record(message: str, level: int = logging.INFO, exc: bool = False) -> logging.LogRecord:
    info = None
    if exc:
        try:
            raise RuntimeError("could not reach mongodb+srv://app:s3cret@cluster0.example/x")
        except RuntimeError:
            info = sys.exc_info()
    return logging.LogRecord("showbug.test", level, __file__, 1, message, None, info)


def test_a_json_message_is_merged_and_anything_else_becomes_msg() -> None:
    fmt = logs.JsonFormatter()
    merged = json.loads(fmt.format(record(json.dumps({"msg": "delivery", "outcome": "sent"}))))
    assert (merged["msg"], merged["outcome"], merged["level"]) == ("delivery", "sent", "INFO")
    assert json.loads(fmt.format(record("plain words")))["msg"] == "plain words"
    assert json.loads(fmt.format(record("[1, 2]")))["msg"] == "[1, 2]"  # JSON, but not an object
    assert merged["ts"].endswith("+00:00") and "T" in merged["ts"]


def test_credentials_are_masked_in_the_message_and_in_the_traceback() -> None:
    fmt = logs.JsonFormatter()
    out = fmt.format(
        record(
            "calling https://user:pw123@hooks.example/x with Bearer abcdefghijklmnop and "
            "key sk-proj-abcdefghijklmnop8 and token sbp_abcdefghijklmnopqrstuv",
            exc=True,
        )
    )
    for secret in ("pw123", "abcdefghijklmnop", "s3cret", "sk-proj", "sbp_abc"):
        assert secret not in out, secret
    assert (
        "https://***@hooks.example/x" in out
    )  # the host stays: it is what tells you where it failed
    assert json.loads(out)["exc"].startswith("Traceback")


def test_a_context_block_binds_ids_for_the_job_in_progress(lines: Lines) -> None:
    log = logging.getLogger("showbug.test")
    with logs.context(job="dlv_1", org="org_a", project="not an id!"):
        log.info("working")
    log.info("after")
    first, after = lines()
    assert (first["job"], first["org"]) == ("dlv_1", "org_a") and "project" not in first
    assert "job" not in after


def test_bind_outside_a_request_or_job_is_a_no_op() -> None:
    logs.bind(org="org_a")  # nothing in progress: must not raise or leak into the next one
    with logs.context():
        assert logs._fields.get() == {}


# --- configure ------------------------------------------------------------------------------------------


def test_configure_is_idempotent_and_quiets_the_libraries_that_log_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    monkeypatch.setenv("LOG_LEVEL", "warning")
    try:
        logs.configure()
        logs.configure()
        ours = [h for h in root.handlers if getattr(h, "showbug", False)]
        assert len(ours) == 1 and isinstance(ours[0].formatter, logs.JsonFormatter)
        assert root.level == logging.WARNING
        assert logging.getLogger("httpx").level == logging.WARNING
    finally:
        root.handlers[:] = before
        root.setLevel(level)


@pytest.mark.blocking_data_plane  # building the real app opens the data plane's sqlite store
async def test_the_real_app_answers_with_a_request_id(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, mongodb_uri=None))
    async with api_client(app) as http:
        response = await http.get("/healthz")
    assert response.status_code == 200 and response.headers["x-request-id"]


def test_the_image_does_not_run_uvicorns_own_access_log() -> None:
    """Its line is plain text and carries the full path with its query string, a signed URL included."""
    dockerfile = (Path(__file__).parent.parent / "Dockerfile").read_text()
    assert '"--no-access-log"' in dockerfile
