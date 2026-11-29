import asyncio
import hashlib
import hmac
import shutil
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import IO, BinaryIO

from .base import READ_PIECE, StorageProvider


class LocalStorage(StorageProvider):
    """Dev adapter: objects on local disk, URLs signed with an HMAC (mimics S3 query-string auth)."""

    def __init__(self, root: Path, secret: str):
        self.root = root.resolve()
        self._secret = secret.encode()

    def _sign(self, key: str, method: str, exp: int) -> str:
        return hmac.new(self._secret, f"{method}:{key}:{exp}".encode(), hashlib.sha256).hexdigest()

    def verify_signature(self, key: str, method: str, exp: int, sig: str) -> bool:
        if exp < time.time():
            return False
        return hmac.compare_digest(self._sign(key, method, exp), sig)

    def _resolve(self, key: str) -> Path:
        full = (self.root / key).resolve()
        if full != self.root and self.root not in full.parents:
            raise ValueError("invalid storage key")
        return full

    async def presign_put(
        self, key: str, *, content_type: str, content_length: int, expires_in_sec: int
    ) -> str:
        # The length is not part of this URL: the dev route (routes/storage.py) caps every body at 8 MB.
        exp = int(time.time()) + expires_in_sec
        return f"/api/v1/storage/{key}?exp={exp}&sig={self._sign(key, 'PUT', exp)}"

    async def presign_get(self, key: str, *, expires_in_sec: int) -> str:
        exp = int(time.time()) + expires_in_sec
        return f"/api/v1/storage/{key}?exp={exp}&sig={self._sign(key, 'GET', exp)}"

    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        def write() -> None:
            path = self._resolve(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)

        await asyncio.to_thread(write)

    async def put_file(
        self, key: str, source: IO[bytes], content_type: str, *, content_encoding: str | None = None
    ) -> None:
        def write() -> None:
            path = self._resolve(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            source.seek(0)
            with path.open("wb") as out:
                shutil.copyfileobj(source, out)

        await asyncio.to_thread(write)

    async def get_object(self, key: str) -> bytes | None:
        try:
            return await asyncio.to_thread(lambda: self._resolve(key).read_bytes())
        except (FileNotFoundError, IsADirectoryError):
            return None

    async def list_sizes(self, prefix: str) -> list[tuple[str, int]]:
        def scan() -> list[tuple[str, int]]:
            base = self._resolve(prefix)
            files = [p for p in base.rglob("*") if p.is_file()] if base.is_dir() else []
            return [(p.relative_to(self.root).as_posix(), p.stat().st_size) for p in files]

        return sorted(await asyncio.to_thread(scan))

    async def list(self, prefix: str) -> list[str]:
        return [key for key, _ in await self.list_sizes(prefix)]

    async def read_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        def open_at() -> BinaryIO:
            handle = self._resolve(key).open("rb")
            handle.seek(start)
            return handle

        handle = await asyncio.to_thread(open_at)
        try:
            left = end - start + 1
            while left > 0 and (
                piece := await asyncio.to_thread(handle.read, min(READ_PIECE, left))
            ):
                left -= len(piece)
                yield piece
        finally:
            await asyncio.to_thread(handle.close)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(lambda: self._resolve(key).unlink(missing_ok=True))
