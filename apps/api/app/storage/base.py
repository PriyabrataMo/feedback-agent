from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from typing import IO

# How much of an object `read_range` hands over at a time.
READ_PIECE = 256 * 1024


class StorageProvider(ABC):
    """
    Cloud-agnostic object storage. One adapter per cloud (local-disk for dev, S3 next, then GCS);
    the rest of the system never sees cloud specifics. See docs/architecture.md "Storage modes".

    The browser uploads media straight to the bucket via presigned PUT URLs, so media bytes
    never pass through our servers (managed and BYOB alike).
    """

    @abstractmethod
    async def presign_put(
        self, key: str, *, content_type: str, content_length: int, expires_in_sec: int
    ) -> str:
        """Short-lived URL the browser can PUT one object to, of exactly `content_length` bytes."""

    @abstractmethod
    async def presign_get(self, key: str, *, expires_in_sec: int) -> str:
        """Short-lived URL the dashboard can GET an object from."""

    @abstractmethod
    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        """Server-side write (used for small event segments the API receives)."""

    @abstractmethod
    async def get_object(self, key: str) -> bytes | None: ...

    async def put_file(
        self, key: str, source: IO[bytes], content_type: str, *, content_encoding: str | None = None
    ) -> None:
        """
        Writes `source`, from its start to its end, as one object, without holding it in memory: the finalised
        recording is tens of megabytes. `content_encoding` is stored with it ("gzip": a browser then unpacks it).
        """
        raise NotImplementedError(f"{type(self).__name__} cannot store a file")

    # `list_sizes` stays above `list`: below the method `list`, the name no longer means the builtin type.
    @abstractmethod
    async def list_sizes(self, prefix: str) -> list[tuple[str, int]]:
        """Keys under a prefix with each object's size in bytes, sorted ascending by key."""

    @abstractmethod
    async def list(self, prefix: str) -> list[str]:
        """Keys under a prefix, sorted ascending."""

    @abstractmethod
    def read_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        """Bytes `start` to `end` (both included) of one object, in pieces: a big object never sits in memory."""

    @abstractmethod
    async def delete(self, key: str) -> None: ...

    async def delete_many(self, keys: Sequence[str]) -> None:
        """Deletes the keys that exist. One call per key here; a store with a batch call overrides it."""
        for key in keys:
            await self.delete(key)

    async def test_connection(self) -> tuple[bool, str | None]:
        """Write, read and delete a probe object. Used by the BYOB onboarding "Test connection" button."""
        import time

        key = f"_probe/{int(time.time() * 1000)}"
        try:
            await self.put_object(key, b"\x01", "application/octet-stream")
            if await self.get_object(key) is None:
                raise RuntimeError("read-back failed")
            await self.delete(key)
            return True, None
        except Exception as e:  # noqa: BLE001 - surfaced to the user as a diagnostic string
            return False, str(e)
