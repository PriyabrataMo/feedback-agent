"""
The development stand-in for presigned object URLs (app/routes/storage.py). test_api.py covers uploads; this covers
reading back. As with a real presigned URL, the signature in the query string is the only credential, so it has to
be bound to the method, the key and the expiry.
"""

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.storage import LocalStorage


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(Settings(data_dir=tmp_path))) as c:
        yield c


def _store(client: TestClient) -> LocalStorage:
    store = client.app.state.local_storage  # type: ignore[attr-defined]
    assert isinstance(store, LocalStorage)
    return store


def test_an_object_put_through_a_signed_url_reads_back_through_a_signed_get(
    client: TestClient,
) -> None:
    store = _store(client)
    put = asyncio.run(
        store.presign_put(
            "prj_a/ses_1/0.bin", content_type="x", content_length=3, expires_in_sec=60
        )
    )
    assert client.put(put, content=b"\x00\x01\x02").status_code == 200
    got = client.get(asyncio.run(store.presign_get("prj_a/ses_1/0.bin", expires_in_sec=60)))
    assert got.status_code == 200
    assert got.content == b"\x00\x01\x02"
    assert got.headers["content-type"] == "application/octet-stream"


@pytest.mark.parametrize("key", ["prj_a/ses_1/missing.bin", "prj_a"])
def test_a_signed_get_of_nothing_there_is_not_found(client: TestClient, key: str) -> None:
    store = _store(client)
    asyncio.run(store.put_object("prj_a/ses_1/0.bin", b"x", "application/octet-stream"))
    got = client.get(asyncio.run(store.presign_get(key, expires_in_sec=60)))  # "prj_a" is a folder
    assert got.status_code == 404


def test_a_signature_is_bound_to_its_method_key_and_expiry(client: TestClient) -> None:
    store = _store(client)
    asyncio.run(store.put_object("prj_a/ses_1/0.bin", b"secret", "application/octet-stream"))
    exp = int(time.time()) + 60
    key = "prj_a/ses_1/0.bin"
    url = f"/api/v1/storage/{key}"
    refused = {
        "a PUT's signature": f"{url}?exp={exp}&sig={store._sign(key, 'PUT', exp)}",
        "another key's": f"{url}?exp={exp}&sig={store._sign('prj_a/ses_1/1.bin', 'GET', exp)}",
        "a later expiry": f"{url}?exp={exp + 3600}&sig={store._sign(key, 'GET', exp)}",
        "expired": f"{url}?exp={exp - 120}&sig={store._sign(key, 'GET', exp - 120)}",
        "an expiry that is not a number": f"{url}?exp=soon&sig={store._sign(key, 'GET', exp)}",
        "no expiry": f"{url}?sig={store._sign(key, 'GET', exp)}",
        "no signature": f"{url}?exp={exp}",
    }
    for why, attempt in refused.items():
        answer = client.get(attempt)
        assert (answer.status_code, answer.content) == (403, b"forbidden"), why
    assert client.get(f"{url}?exp={exp}&sig={store._sign(key, 'GET', exp)}").content == b"secret"
