"""Replay and playback as the dashboard's session routes serve them (app/routes/org_sessions.py)."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.routes.org_sessions import events_of, media_of

H = {"X-Public-Key": "pk_dev_demo", "Origin": "http://localhost:3000"}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as c:
        yield c


@pytest.fixture
def session(client):
    r = client.post("/api/v1/sessions", headers=H, json={"url": "http://localhost:3000/demo"})
    assert r.status_code == 201
    return client.app.state.store.get(r.json()["sessionId"])


def request(client, **headers):
    return SimpleNamespace(app=client.app, headers=headers)


def put(client, key, body):
    asyncio.run(client.app.state.local_storage.put_object(key, body, "application/octet-stream"))


def fetch(client, session, view, **headers):
    """The response a view answers with and the bytes of its body, read from the stream a piece at a time."""

    async def go():
        response = await view(request(client, **headers), session)
        stream = getattr(response, "body_iterator", None)
        body = response.body if stream is None else b"".join([c async for c in stream])
        return response, body

    return asyncio.run(go())


def events(client, session):
    return json.loads(fetch(client, session, events_of)[1])


def test_events_empty_when_none_recorded(client, session):
    assert events(client, session) == []


def test_events_concatenated_in_segment_order(client, session):
    for seq, recorded in ((1, [{"timestamp": 3}, {"timestamp": 4}]), (0, [{"timestamp": 1}])):
        r = client.post(
            f"/api/v1/sessions/{session.id}/events",
            headers=H,
            json={"seq": seq, "events": recorded},
        )
        assert r.status_code == 200
    assert [e["timestamp"] for e in events(client, session)] == [1, 3, 4]


def test_events_skips_corrupt_lines_and_non_objects(client, session):
    body = b'{"type":4,"timestamp":1}\nnot json\n\n[1,2]\n{"type":2,"timestamp":2}'
    put(client, f"{session.prefix}/events/000000.ndjson", body)
    assert [e["type"] for e in events(client, session)] == [4, 2]


def test_media_supports_byte_ranges(client, session):
    put(client, f"{session.prefix}/media/000000.webm", b"0123456789")
    put(client, f"{session.prefix}/media/000001.webm", b"ABCDEFGHIJ")

    def get(**headers):
        return fetch(client, session, media_of, **headers)

    full, body = get()
    assert full.status_code == 200 and body == b"0123456789ABCDEFGHIJ"
    assert full.headers["accept-ranges"] == "bytes" and full.headers["content-length"] == "20"
    part, body = get(range="bytes=8-11")
    assert part.status_code == 206 and body == b"89AB"
    assert part.headers["content-range"] == "bytes 8-11/20"
    assert get(range="bytes=15-")[1] == b"FGHIJ"
    assert get(range="bytes=-3")[1] == b"HIJ"
    assert get(range="bytes=99-")[0].status_code == 416
