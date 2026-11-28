"""Acceptance tests for the SDK contract; mirrors the original Next.js smoke test, plus extras."""

import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.projects import Project, ProjectRegistry
from app.sessions import SessionStore

KEY = {"X-Public-Key": "pk_dev_demo"}
OK = {"Origin": "http://localhost:3000"}
H = {**KEY, **OK}


def stored(c, sid):
    """A session as the dashboard shows it, read straight from the store."""
    return c.app.state.store.get(sid).to_api()


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))  # no OPENAI key -> mock agent
    with TestClient(app) as c:
        yield c


@pytest.fixture
def session_id(client):
    r = client.post(
        "/api/v1/sessions",
        headers=H,
        json={"url": "http://localhost:3000/demo", "user": {"userId": "u1"}},
    )
    assert r.status_code == 201
    return r.json()["sessionId"]


def upload_url(client, sid, seq, size=6):
    r = client.post(
        f"/api/v1/sessions/{sid}/upload-url",
        headers=H,
        json={"seq": seq, "contentType": "video/webm", "size": size},
    )
    assert r.status_code == 200
    return r.json()["url"]


def test_auth_gates(client):
    assert client.post("/api/v1/sessions", headers=OK, json={}).status_code == 401
    assert (
        client.post("/api/v1/sessions", headers={**OK, "X-Public-Key": "nope"}, json={}).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/sessions", headers={**KEY, "Origin": "http://localhost:3001"}, json={}
        ).status_code
        == 403
    )
    assert client.post("/api/v1/sessions", headers=KEY, json={}).status_code == 403
    # auth failures must not carry CORS headers
    r = client.post("/api/v1/sessions", headers={**KEY, "Origin": "http://evil.example"}, json={})
    assert "access-control-allow-origin" not in r.headers


def test_create_session_contract(client):
    r = client.post(
        "/api/v1/sessions", headers=H, json={"url": "u", "user": {"userId": "u1", "evil": "x"}}
    )
    body = r.json()
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert body["sessionId"].startswith("ses_") and body["maxSessionSeconds"] == 180
    rt = body["realtime"]
    assert set(rt) == {
        "provider",
        "model",
        "clientSecret",
        "expiresAt",
        "connectUrl",
        "instructions",
    }
    assert rt["provider"] == "mock"
    detail = stored(client, body["sessionId"])
    assert detail["endUser"] == {"userId": "u1"}  # unknown keys dropped


def test_upload_and_signatures(client, session_id):
    url = upload_url(client, session_id, 0)
    assert url.startswith("/api/v1/storage/")
    assert (
        client.put(url[:-2] + ("00" if url[-2:] != "00" else "11"), content=b"x").status_code == 403
    )  # tampered
    assert client.put(url, content=b"chunk0").status_code == 200
    assert client.get(url).status_code == 403  # PUT signature can't GET
    assert (
        client.post(
            f"/api/v1/sessions/{session_id}/upload-url", headers=H, json={"seq": -1}
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/v1/sessions/{session_id}/upload-url", headers=H, json={"seq": "1"}
        ).status_code
        == 400
    )
    assert (
        client.post("/api/v1/sessions/ses_nope/upload-url", headers=H, json={"seq": 0}).status_code
        == 404
    )


def test_the_dev_storage_route_refuses_a_body_over_its_cap_and_stops_reading_at_it(
    client, session_id
):
    import asyncio

    import httpx

    url = upload_url(client, session_id, 0)
    cap = 8_000_000
    assert (
        client.put(url, content=b"x" * (cap + 1)).status_code == 413
    )  # declared in Content-Length
    assert client.put(url, content=b"x" * cap).status_code == 200  # at the cap it is kept

    pulled = []

    async def endless():  # no Content-Length: the size is only known by counting, and it never ends
        for n in range(40):
            pulled.append(n)
            yield b"x" * 1_000_000

    async def put_it():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return (await c.put(url, content=endless())).status_code

    assert asyncio.run(put_it()) == 413
    assert len(pulled) <= cap // 1_000_000 + 2, "the route read on past its cap"


def test_expired_signature_and_path_traversal(client, session_id):
    store = client.app.state.local_storage
    exp = int(time.time()) - 5
    sig = store._sign("a/b", "PUT", exp)
    assert client.put(f"/api/v1/storage/a/b?exp={exp}&sig={sig}", content=b"x").status_code == 403
    exp = int(time.time()) + 60
    key = "../../escape"
    sig = store._sign(key, "PUT", exp)
    assert client.put(f"/api/v1/storage/{key}?exp={exp}&sig={sig}", content=b"x").status_code in (
        403,
        404,
    )
    assert not (store.root.parent / "escape").exists()


def test_events(client, session_id):
    ok = client.post(
        f"/api/v1/sessions/{session_id}/events",
        headers=H,
        json={"seq": 0, "events": [{"type": 4}, {"type": 2}]},
    )
    assert ok.status_code == 200
    assert (
        client.post(f"/api/v1/sessions/{session_id}/events", headers=H, json={"seq": 0}).status_code
        == 400
    )
    assert (
        client.post(f"/api/v1/sessions/{session_id}/events", headers=H, content=b"nope").status_code
        == 400
    )
    big = client.post(
        f"/api/v1/sessions/{session_id}/events",
        headers=H,
        json={"seq": 1, "events": ["x" * 1_100_000]},
    )
    assert big.status_code == 413


def test_end_media_and_dashboard(client, session_id):
    for seq, data in enumerate([b"chunk0", b"chunk1"]):
        assert client.put(upload_url(client, session_id, seq), content=data).status_code == 200
    r = client.post(
        f"/api/v1/sessions/{session_id}/end",
        headers=H,
        json={
            "transcript": [
                {"role": "agent", "text": "Hello!", "at": 10},
                {"role": "weird", "text": 5},
            ],
            "context": {
                "consoleErrors": [],
                "failedRequests": [],
                "clicks": [{"selector": f"#b{i}"} for i in range(30)] + ["junk"],
            },
            "usage": {
                "responses": 2,
                "input": {"text": 5, "bad": "x"},
                "n": float("nan") if False else 1,
            },
        },
    )
    assert r.status_code == 200
    detail = stored(client, session_id)
    assert detail["status"] == "ended" and detail["endedAt"]
    assert detail["transcript"][1] == {"role": "user", "text": "5", "at": 0}
    assert [c["selector"] for c in detail["context"]["clicks"]] == [f"#b{i}" for i in range(21, 30)]
    assert detail["context"]["clicks"][0] == {"selector": "#b21", "text": "", "at": 0}
    assert detail["usage"] == {"responses": 2, "input": {"text": 5}, "n": 1}


def test_rate_limit(tmp_path):
    reg = ProjectRegistry([Project("p", "pk_dev_demo", ("http://localhost:3000",), 180, 2)])
    with TestClient(create_app(Settings(data_dir=tmp_path), projects=reg)) as c:
        codes = [c.post("/api/v1/sessions", headers=H, json={}).status_code for _ in range(3)]
    assert codes == [201, 201, 429]


def test_session_cap_grace(tmp_path):
    reg = ProjectRegistry([Project("p", "pk_dev_demo", ("http://localhost:3000",), 1, 30)])
    app = create_app(Settings(data_dir=tmp_path), projects=reg)
    with TestClient(app) as c:
        sid = c.post("/api/v1/sessions", headers=H, json={}).json()["sessionId"]
        first = c.post(f"/api/v1/sessions/{sid}/upload-url", headers=H, json={"seq": 0, "size": 1})
        assert first.status_code == 200
        # age the session past cap + grace
        app.state.store._db.execute("UPDATE sessions SET started_at='2000-01-01T00:00:00.000Z'")
        assert (
            c.post(f"/api/v1/sessions/{sid}/upload-url", headers=H, json={"seq": 0}).status_code
            == 410
        )


def test_other_projects_session_is_404(tmp_path):
    reg = ProjectRegistry(
        [
            Project("p1", "pk_dev_demo", ("http://localhost:3000",), 180, 30),
            Project("p2", "pk_other", ("http://localhost:3000",), 180, 30),
        ]
    )
    with TestClient(create_app(Settings(data_dir=tmp_path), projects=reg)) as c:
        sid = c.post("/api/v1/sessions", headers=H, json={}).json()["sessionId"]
        other = {"X-Public-Key": "pk_other", **OK}
        assert c.post(f"/api/v1/sessions/{sid}/end", headers=other, json={}).status_code == 404


def test_preflight_and_production_guards(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as c:
        ok = c.options(
            "/api/v1/sessions",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
        )
        assert (
            ok.status_code == 204
            and ok.headers["access-control-allow-origin"] == "http://localhost:3000"
        )
        evil = c.options("/api/v1/sessions", headers={"Origin": "http://evil.example"})
        assert evil.status_code == 204 and evil.headers["access-control-allow-origin"] == ""
    with TestClient(create_app(Settings(data_dir=tmp_path, environment="production"))) as c:
        assert c.put("/api/v1/storage/a?exp=9999999999&sig=x", content=b"x").status_code == 404


def test_store_persists(tmp_path):
    s = SessionStore(str(tmp_path / "x.db"))
    s.create(
        id="ses_1",
        project_id="p",
        url="u",
        user_agent="ua",
        end_user=None,
        realtime_provider="mock",
        prefix="p/ses_1",
    )
    assert SessionStore(str(tmp_path / "x.db")).get("ses_1").status == "active"


def test_end_keeps_navigations(client, session_id):
    navs = [
        {"url": f"http://localhost:3000/p{i}", "from": "/", "title": "T", "at": i, "evil": "x"}
        for i in range(40)
    ]
    r = client.post(
        f"/api/v1/sessions/{session_id}/end",
        headers=H,
        json={
            "context": {
                "consoleErrors": [],
                "failedRequests": [],
                "clicks": [],
                "navigations": ["junk", *navs],
            }
        },
    )
    assert r.status_code == 200
    saved = stored(client, session_id)["context"]["navigations"]
    assert (
        len(saved) == 30
        and saved[-1]["url"].endswith("/p39")
        and set(saved[0]) == {"url", "from", "title", "at"}
    )


def test_session_url_is_stored_without_query_or_credentials(client):
    r = client.post(
        "/api/v1/sessions",
        headers=H,
        json={"url": "http://user:pw@localhost:3000/orders/7?token=secret&e=a@b.c#frag"},
    )
    assert r.status_code == 201
    detail = stored(client, r.json()["sessionId"])
    assert detail["url"] == "http://localhost:3000/orders/7"


def test_end_masks_navigation_urls(client, session_id):
    nav = {"url": "http://localhost:3000/a?token=x", "from": "http://localhost:3000/?q=1#top"}
    r = client.post(
        f"/api/v1/sessions/{session_id}/end",
        headers=H,
        json={"context": {"navigations": [{**nav, "title": "T", "at": 1}]}},
    )
    assert r.status_code == 200
    saved = stored(client, session_id)["context"]["navigations"]
    assert saved == [
        {"url": "http://localhost:3000/a", "from": "http://localhost:3000/", "title": "T", "at": 1}
    ]


def test_end_keeps_bounded_diagnostic_metadata(client, session_id):
    logs = [
        {"level": "info", "message": f"message {i}", "at": i, "ignored": "x"} for i in range(105)
    ]
    requests = [
        {
            "type": "xhr" if i % 2 else "fetch",
            "method": "GET",
            "url": f"https://example.test/items/{i}?token=must-not-be-stored#fragment",
            "status": 500 if i == 104 else 200,
            "durationMs": i,
            "at": i,
            "headers": {"Authorization": "must not be stored"},
        }
        for i in range(105)
    ]
    r = client.post(
        f"/api/v1/sessions/{session_id}/end",
        headers=H,
        json={"context": {"consoleLogs": logs, "networkRequests": requests}},
    )
    assert r.status_code == 200
    context = stored(client, session_id)["context"]
    assert len(context["consoleLogs"]) == 100
    assert context["consoleLogs"][0] == {"level": "info", "message": "message 5", "at": 5}
    assert len(context["networkRequests"]) == 100
    assert context["networkRequests"][-1] == {
        "type": "fetch",
        "method": "GET",
        "url": "https://example.test/items/104",
        "status": 500,
        "durationMs": 104,
        "at": 104,
    }
    assert context["failedRequests"] == [context["networkRequests"][-1]]


@pytest.mark.parametrize("env", ["production", "Production", "prod", "staging", "PRODUCTION "])
def test_dev_routes_fail_closed_outside_development(tmp_path, env):
    with TestClient(create_app(Settings(data_dir=tmp_path, environment=env))) as c:
        assert c.put("/api/v1/storage/a?exp=9999999999&sig=x", content=b"x").status_code == 404


def test_upload_url_ignores_client_content_type(client, session_id):
    r = client.post(
        f"/api/v1/sessions/{session_id}/upload-url",
        headers=H,
        json={"seq": 0, "contentType": "text/html", "size": 1},
    )
    assert r.status_code == 200
    assert r.json()["key"].endswith(".webm")
    assert "text%2Fhtml" not in r.json()["url"] and "text/html" not in r.json()["url"]


def test_oversized_and_malformed_bodies(client, session_id):
    url = f"/api/v1/sessions/{session_id}/events"
    assert client.post(url, headers=H, content=b"x" * 1_000_001).status_code == 413
    assert client.post(url, headers=H, content=b"[" * 100_000).status_code == 400
    assert client.post(url, headers=H, content=b'{"seq":0,"events":[{"x":NaN}]}').status_code == 400
    assert (
        client.post(url, headers=H, content=b'{"seq":0,"events":[{"t":"\\ud800"}]}').status_code
        == 200
    )


def test_session_quota_is_atomic(tmp_path):
    import asyncio

    import httpx

    from app.realtime.mock import MockProvider

    class SlowProvider(MockProvider):
        async def create_client_session(self, **kwargs):
            await asyncio.sleep(0.05)
            return await super().create_client_session(**kwargs)

    registry = ProjectRegistry([Project("proj_q", "pk_q", ("http://localhost:3000",), 180, 5)])
    app = create_app(Settings(data_dir=tmp_path), projects=registry, realtime=SlowProvider())

    async def go():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t"
        ) as c:
            rs = await asyncio.gather(
                *[
                    c.post("/api/v1/sessions", headers={"X-Public-Key": "pk_q", **OK}, json={})
                    for _ in range(20)
                ]
            )
            return [r.status_code for r in rs]

    codes = asyncio.run(go())
    assert codes.count(201) == 5 and codes.count(429) == 15


def test_an_ended_session_takes_no_more_chunks_and_keeps_its_transcript(client, session_id):
    end = f"/api/v1/sessions/{session_id}/end"
    first = '{"transcript": [{"role": "user", "text": "first", "at": 1e999}]}'
    assert client.post(end, headers=H, content=first).status_code == 200
    again = {"transcript": [{"role": "user", "text": "rewritten"}]}
    assert client.post(end, headers=H, json=again).status_code == 200
    # The repeat changed nothing, and the non-finite number was not stored.
    assert stored(client, session_id)["transcript"] == [{"role": "user", "text": "first", "at": 0}]
    events = client.post(
        f"/api/v1/sessions/{session_id}/events", headers=H, json={"seq": 0, "events": []}
    )
    assert events.status_code == 409 and events.json() == {"error": "session_ended"}
    upload = client.post(f"/api/v1/sessions/{session_id}/upload-url", headers=H, json={"seq": 0})
    assert upload.status_code == 409


def test_an_expired_session_is_closed(tmp_path):
    reg = ProjectRegistry([Project("p", "pk_dev_demo", ("http://localhost:3000",), -4000, 30)])
    with TestClient(create_app(Settings(data_dir=tmp_path), projects=reg)) as c:
        sid = c.post("/api/v1/sessions", headers=H, json={}).json()["sessionId"]
        for path, body in (
            ("upload-url", {"seq": 0}),
            ("events", {"seq": 0, "events": []}),
            ("end", {}),
        ):
            r = c.post(f"/api/v1/sessions/{sid}/{path}", headers=H, json=body)
            assert r.status_code == 410 and r.json() == {"error": "session_expired"}


def test_a_session_has_a_budget_of_segments_and_upload_urls(client, session_id, monkeypatch):
    from app.routes import sdk

    monkeypatch.setattr(sdk, "SESSION_MAX_EVENT_SEGMENTS", 2)
    monkeypatch.setattr(sdk, "SESSION_MAX_MEDIA_URLS", 1)
    events = f"/api/v1/sessions/{session_id}/events"
    codes = [
        client.post(events, headers=H, json={"seq": i, "events": []}).status_code for i in range(3)
    ]
    assert codes == [200, 200, 429]
    upload = f"/api/v1/sessions/{session_id}/upload-url"
    assert client.post(upload, headers=H, json={"seq": 0, "size": 1}).status_code == 200
    over = client.post(upload, headers=H, json={"seq": 1, "size": 1})
    assert over.status_code == 429 and over.json() == {"error": "session_quota"}


def test_a_dev_session_needs_a_size_and_has_a_byte_budget(client, session_id, monkeypatch):
    from app.routes import sdk

    upload = f"/api/v1/sessions/{session_id}/upload-url"
    for body in ({"seq": 0}, {"seq": 0, "size": 0}, {"seq": 0, "size": 4_000_001}):
        refused = client.post(upload, headers=H, json=body)
        assert refused.status_code == 400 and refused.json() == {"error": "bad_size"}
    monkeypatch.setattr(sdk, "SESSION_MAX_MEDIA_BYTES", 10)
    sizes = [4, 4, 4, 2, 1]
    codes = [
        client.post(upload, headers=H, json={"seq": i, "size": n}).status_code
        for i, n in enumerate(sizes)
    ]
    assert codes == [200, 200, 429, 200, 429]
    monkeypatch.setattr(sdk, "SESSION_MAX_EVENT_BYTES", 8)
    events = f"/api/v1/sessions/{session_id}/events"
    # `{"t":1}` is 7 bytes as stored: a second one would pass the budget of 8.
    assert (
        client.post(events, headers=H, json={"seq": 0, "events": [{"t": 1}, 5]}).status_code == 200
    )
    assert client.post(events, headers=H, json={"seq": 1, "events": [{"t": 2}]}).status_code == 429


def test_monthly_limit(tmp_path):
    project = Project("p", "pk_dev_demo", ("http://localhost:3000",), 180, 30, 1)
    with TestClient(
        create_app(Settings(data_dir=tmp_path), projects=ProjectRegistry([project]))
    ) as c:
        assert c.post("/api/v1/sessions", headers=H, json={}).status_code == 201
        assert c.post("/api/v1/sessions", headers=H, json={}).status_code == 429


def test_end_redacts_card_numbers(client, session_id):
    card = "4242 4242 4242 4242"
    body = {
        "transcript": [{"role": "user", "text": f"my card is {card}", "at": 1}],
        "context": {
            "consoleLogs": [{"level": "log", "message": f"pay {card}", "at": 1}],
            "clicks": [{"selector": "#pay", "text": f"Pay with {card}"}],
        },
    }
    assert (
        client.post(f"/api/v1/sessions/{session_id}/end", headers=H, json=body).status_code == 200
    )
    detail = stored(client, session_id)
    assert detail["transcript"][0]["text"] == "my card is [REDACTED]"
    assert "4242" not in str(detail["context"])
