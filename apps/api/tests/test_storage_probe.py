"""
The connection probe every store inherits (StorageProvider.test_connection; S3 has its own, in test_s3.py): it
writes, reads back and deletes one object, and turns any failure into a diagnostic instead of raising.
"""

from pathlib import Path

import pytest

from app.storage import LocalStorage


@pytest.fixture
def store(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "objects", "test-secret")


async def test_a_working_store_passes_and_keeps_no_probe(store: LocalStorage) -> None:
    assert await store.test_connection() == (True, None)
    assert await store.list("_probe/") == []


async def test_a_store_that_cannot_read_back_what_it_wrote_fails(
    store: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(_key: str) -> bytes | None:
        return None

    monkeypatch.setattr(store, "get_object", nothing)
    assert await store.test_connection() == (False, "read-back failed")


async def test_a_store_that_cannot_write_says_why_instead_of_raising(
    store: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(_key: str, _body: bytes, _content_type: str) -> None:
        raise PermissionError("read-only file system")

    monkeypatch.setattr(store, "put_object", refuse)
    assert await store.test_connection() == (False, "read-only file system")
