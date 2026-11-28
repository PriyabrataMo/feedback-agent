"""Linear and GitHub can be pointed at fakes in development and tests, never in production."""

import json

import httpx
import pytest

from app.config import Settings
from app.integrations.providers import _Redirect

HOSTS = {"api.linear.app": "http://127.0.0.1:8116", "api.github.com": "http://127.0.0.1:8117"}


async def test_a_provider_host_is_sent_to_the_fake_and_other_hosts_are_not() -> None:
    seen: list[str] = []
    transport = _Redirect(HOSTS)
    transport._real = httpx.MockTransport(lambda r: seen.append(str(r.url)) or httpx.Response(200))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.post("https://api.linear.app/graphql", json={})
        await client.get("https://api.github.com/user?x=1")
        await client.get("https://hooks.example/in")
    assert seen == [
        "http://127.0.0.1:8116/graphql",
        "http://127.0.0.1:8117/user?x=1",
        "https://hooks.example/in",
    ]


def test_production_never_reads_the_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROVIDER_URLS", json.dumps(HOSTS))
    monkeypatch.setenv("APP_ENV", "development")
    assert Settings.from_env().provider_urls == HOSTS
    monkeypatch.setenv("APP_ENV", "production")
    assert Settings.from_env().provider_urls == {}
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PROVIDER_URLS", "not json")
    assert Settings.from_env().provider_urls == {}
