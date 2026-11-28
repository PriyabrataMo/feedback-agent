"""
The demo sign-in's limiter: five wrong passwords a minute lock out one client address and nobody else.

The login form posts through the Next.js server, so the API only sees the visitor's address if the web server
forwards it in `X-Forwarded-For` and uvicorn (--proxy-headers, FORWARDED_ALLOW_IPS) believes it. These tests drive
the route from chosen addresses, and through uvicorn's own proxy-headers middleware the way the deployment does.
A password check costs about 100 ms, so a test that needs many failures fills `_demo_failures` instead.
"""

import dataclasses
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from app_kit import assert_error, make_app
from fastapi import FastAPI
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.ratelimit import address_key, hash_ip
from app.routes import dashboard
from app.state import Services
from app.tenancy import accounts, passwords

URL = "/api/v1/auth/demo"
GOOD = {"email": "demo@example.com", "password": "correct horse battery"}
BAD = {**GOOD, "password": "wrong"}
HASH = passwords._hash_sync(GOOD["password"])


@pytest.fixture(autouse=True)
def fresh_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accounts, "_demo_failures", [])


@pytest.fixture
def app(services: Services) -> FastAPI:
    settings = dataclasses.replace(
        services.settings,
        environment="preprod",
        demo_login_email="demo@example.com",
        demo_login_password_hash=HASH,
    )
    return make_app(dataclasses.replace(services, settings=settings), dashboard.router)


@asynccontextmanager
async def from_address(app: object, host: str) -> AsyncIterator[httpx.AsyncClient]:
    """A client whose requests arrive from `host`, as the socket peer."""
    transport = httpx.ASGITransport(app=app, client=(host, 1234))  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def attempt(app: object, host: str, body: dict[str, str]) -> httpx.Response:
    async with from_address(app, host) as http:
        return await http.post(URL, json=body)


def fail_as(address: str, times: int, *, ago: float = 0.0) -> None:
    accounts._demo_failures.extend([(time.monotonic() - ago, address_key(address))] * times)


# --- one address at a time -------------------------------------------------------------------------


async def test_five_wrong_passwords_lock_one_address_and_nobody_else(app: FastAPI):
    for _ in range(5):
        assert_error(await attempt(app, "203.0.113.9", BAD), 401, "invalid_credentials")
    # Locked, even for the right password; and the lock names how long it lasts.
    locked = await attempt(app, "203.0.113.9", GOOD)
    assert_error(locked, 429, "rate_limited")
    assert locked.headers["retry-after"] == "60"
    assert (await attempt(app, "198.51.100.4", GOOD)).status_code == 200


async def test_failures_from_many_addresses_never_lock_everyone_out(app: FastAPI):
    fail_as("198.51.100.1", 1)
    accounts._demo_failures.extend((time.monotonic(), f"198.51.100.{i}") for i in range(2, 200))
    # Far past the old ceiling of 60 failures a minute from everyone, which refused every sign-in.
    assert (await attempt(app, "203.0.113.50", GOOD)).status_code == 200


async def test_a_failure_is_forgotten_after_a_minute(app: FastAPI):
    fail_as("203.0.113.9", 5, ago=61)
    assert (await attempt(app, "203.0.113.9", GOOD)).status_code == 200
    assert accounts._demo_failures == []


async def test_an_address_that_cannot_be_told_shares_one_bucket(app: FastAPI):
    fail_as("", 5)  # no peer address at all: still limited, not exempt
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=None),  # type: ignore[arg-type]
        base_url="http://test",
    ) as http:
        assert_error(await http.post(URL, json=GOOD), 429, "rate_limited")


# --- what counts as one address --------------------------------------------------------------------


async def test_ipv6_addresses_in_one_slash_64_share_a_bucket(app: FastAPI):
    for host in (
        "2001:db8:1:2::1",
        "2001:db8:1:2:aaaa::2",
        "2001:db8:1:2:bbbb:cccc:dddd:3",
        "2001:db8:1:2::4",
        "2001:db8:1:2::5",
    ):
        assert_error(await attempt(app, host, BAD), 401, "invalid_credentials")
    assert_error(await attempt(app, "2001:db8:1:2:ffff::9", GOOD), 429, "rate_limited")
    assert (
        await attempt(app, "2001:db8:1:3::1", GOOD)
    ).status_code == 200  # the next /64 is someone else


async def test_an_ipv4_address_and_its_ipv6_mapped_form_are_one_address(app: FastAPI):
    fail_as("203.0.113.9", 5)
    assert_error(await attempt(app, "::ffff:203.0.113.9", GOOD), 429, "rate_limited")
    assert (await attempt(app, "::ffff:203.0.113.10", GOOD)).status_code == 200


@pytest.mark.parametrize(
    ("host", "key"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
        ("2001:db8:1:2::", "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.9", "203.0.113.9"),
        ("", ""),
        ("not-an-address", "not-an-address"),
    ],
)
def test_address_key(host: str, key: str):
    assert address_key(host) == key


def test_hash_ip_is_a_stable_salted_digest_that_hides_the_address():
    digest = hash_ip("203.0.113.9", "salt-a")
    assert digest == hash_ip("203.0.113.9", "salt-a")
    assert len(digest) == 32 and set(digest) <= set("0123456789abcdef")
    assert digest != hash_ip("203.0.113.9", "salt-b")  # another salt, another digest
    assert digest != hash_ip("203.0.113.10", "salt-a")  # another address, another digest
    assert "203.0.113.9" not in digest


# --- through the proxy headers, as deployed --------------------------------------------------------


async def test_the_forwarded_address_is_the_key_when_uvicorn_believes_the_header(app: FastAPI):
    """One peer, the web container, passing on different visitors: each visitor has a bucket of their own."""
    behind_the_web_server = ProxyHeadersMiddleware(app, trusted_hosts="*")
    async with from_address(behind_the_web_server, "172.18.0.5") as web:

        def as_visitor(address: str | None) -> dict[str, str]:
            return {"X-Forwarded-For": address} if address else {}

        for _ in range(5):
            bad = await web.post(URL, json=BAD, headers=as_visitor("203.0.113.9"))
            assert_error(bad, 401, "invalid_credentials")
        assert_error(
            await web.post(URL, json=GOOD, headers=as_visitor("203.0.113.9")), 429, "rate_limited"
        )
        other = await web.post(URL, json=GOOD, headers=as_visitor("198.51.100.4"))
        assert other.status_code == 200, other.text


async def test_without_the_forwarded_address_every_visitor_shares_the_web_servers(app: FastAPI):
    """Why the web server forwards it: this is what five wrong passwords did to everyone before."""
    behind_the_web_server = ProxyHeadersMiddleware(app, trusted_hosts="*")
    fail_as("172.18.0.5", 5)
    async with from_address(behind_the_web_server, "172.18.0.5") as web:
        assert_error(await web.post(URL, json=GOOD), 429, "rate_limited")
        assert (
            await web.post(URL, json=GOOD, headers={"X-Forwarded-For": "198.51.100.4"})
        ).status_code == 200


# --- memory ----------------------------------------------------------------------------------------


async def test_the_failure_list_is_bounded_and_keeps_the_newest(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(accounts, "_DEMO_TRACKED", 50)
    accounts._demo_failures.extend((time.monotonic(), f"198.51.100.{i}") for i in range(80))
    assert_error(await attempt(app, "203.0.113.9", BAD), 401, "invalid_credentials")
    assert len(accounts._demo_failures) == 50
    assert accounts._demo_failures[-1][1] == "203.0.113.9"
    assert accounts._demo_failures[0][1] == "198.51.100.31"
