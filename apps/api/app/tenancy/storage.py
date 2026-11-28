"""
Object storage that cannot leave its tenant.

Every object lives at `<org>/<project>/<session>/(media|events)/<seq>.<ext>` (what the browser and the
SDK write), or `<org>/<project>/<session>/final/(media.<ext>|events.json.gz)` (what the worker makes of
them when the session is over), and a TenantStorage is built from a scope, so each key and each list or delete prefix it is handed is checked against that
scope first. A key that is not exactly this shape, or names another org or project, is refused
before the provider sees it. That is what stops a traversal (`..`), a stray slash, a foreign id or an
org-wide prefix from a project-scoped caller.

The checks refuse with TenancyViolation, a bug rather than an answer: keys are built by the server
from ids it validated, so one that fails means code went wrong. User input that reaches a key (the
sequence number, the file type) is checked first and answers with an ordinary 400.

A prefix always ends in `/` before it reaches the provider. Without it, listing `org_1` on a store
with plain string-prefix matching (S3) also returns `org_10/...`, which is the other tenant's data.
"""

import re
from collections.abc import AsyncIterator
from typing import IO, Final

from ..db import ID_PATTERN, TenancyViolation
from ..storage import StorageProvider
from .errors import DomainError
from .scope import OrgScope, ProjectScope

_ID: Final = ID_PATTERN.removeprefix("^").removesuffix("$")
_OBJECT: Final = re.compile(
    rf"({_ID})/({_ID})/({_ID})/(?:media/[0-9]{{6}}\.(?:webm|mp4)|events/[0-9]{{6}}\.ndjson"
    r"|final/(?:media\.(?:webm|mp4)|events\.json\.gz))"
)
_PREFIX: Final = re.compile(rf"({_ID})(?:/({_ID})(?:/({_ID})(?:/(?:media|events|final))?)?)?/")

MAX_SEQ: Final = 999_999
MEDIA_EXTENSIONS: Final = ("webm", "mp4")


class TenantStorage:
    def __init__(self, provider: StorageProvider, scope: OrgScope | ProjectScope):
        self._provider = provider
        self.scope = scope
        self.prefix = f"{scope.prefix}/"

    # --- keys: built from validated parts, then checked like any other -----------------------------

    def media_key(self, session_id: str, seq: int, ext: str) -> str:
        if ext not in MEDIA_EXTENSIONS:
            raise DomainError("bad_request")
        return self._key(session_id, f"media/{_seq(seq)}.{ext}")

    def events_key(self, session_id: str, seq: int) -> str:
        return self._key(session_id, f"events/{_seq(seq)}.ndjson")

    def final_media_key(self, session_id: str, ext: str) -> str:
        if ext not in MEDIA_EXTENSIONS:
            raise DomainError("bad_request")
        return self._key(session_id, f"final/media.{ext}")

    def final_events_key(self, session_id: str) -> str:
        return self._key(session_id, "final/events.json.gz")

    def session_prefix(self, session_id: str) -> str:
        return self.check_prefix(f"{self._project().session_prefix(session_id)}/")

    def _project(self) -> ProjectScope:
        if not isinstance(self.scope, ProjectScope):
            raise TenancyViolation("an org scope cannot build object keys")
        return self.scope

    def _key(self, session_id: str, rest: str) -> str:
        return self.check_key(f"{self._project().session_prefix(session_id)}/{rest}")

    # --- the checks --------------------------------------------------------------------------------

    def check_key(self, key: str) -> str:
        match = _OBJECT.fullmatch(key) if isinstance(key, str) else None
        if match is None:
            raise TenancyViolation("storage key is not a tenant object key")
        self._check_owner(match.group(1), match.group(2))
        return key

    def check_prefix(self, prefix: str) -> str:
        """Returns the prefix with its trailing slash. A project scope may not list its whole org."""
        if not isinstance(prefix, str):
            raise TenancyViolation("storage prefix is not a string")
        normalised = prefix if prefix.endswith("/") else f"{prefix}/"
        match = _PREFIX.fullmatch(normalised)
        if match is None:
            raise TenancyViolation("storage prefix is not a tenant prefix")
        self._check_owner(match.group(1), match.group(2))
        return normalised

    def _check_owner(self, org_id: str, project_id: str | None) -> None:
        if org_id != self.scope.org_id:
            raise TenancyViolation("storage path belongs to another org")
        if isinstance(self.scope, ProjectScope) and project_id != self.scope.project_id:
            raise TenancyViolation("storage path is outside the project")

    # --- the provider, behind the checks -----------------------------------------------------------

    async def presign_put(
        self, key: str, *, content_type: str, content_length: int, expires_in_sec: int
    ) -> str:
        return await self._provider.presign_put(
            self.check_key(key),
            content_type=content_type,
            content_length=content_length,
            expires_in_sec=expires_in_sec,
        )

    async def presign_get(self, key: str, *, expires_in_sec: int) -> str:
        return await self._provider.presign_get(self.check_key(key), expires_in_sec=expires_in_sec)

    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        await self._provider.put_object(self.check_key(key), body, content_type)

    async def put_file(
        self, key: str, source: IO[bytes], content_type: str, *, content_encoding: str | None = None
    ) -> None:
        await self._provider.put_file(
            self.check_key(key), source, content_type, content_encoding=content_encoding
        )

    async def get_object(self, key: str) -> bytes | None:
        return await self._provider.get_object(self.check_key(key))

    async def delete(self, key: str) -> None:
        await self._provider.delete(self.check_key(key))

    def read_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        return self._provider.read_range(self.check_key(key), start, end)

    # `list_sizes` stays above `list`: below the method `list`, the name no longer means the builtin type.
    async def list_sizes(self, prefix: str | None = None) -> list[tuple[str, int]]:
        """Like `list`, with each object's size in bytes."""
        checked = self.prefix if prefix is None else self.check_prefix(prefix)
        found = await self._provider.list_sizes(checked)
        return [(key, size) for key, size in found if key.startswith(checked)]

    async def list(self, prefix: str | None = None) -> list[str]:
        """Keys under `prefix`, default the whole scope. Anything the provider returns from outside is dropped."""
        checked = self.prefix if prefix is None else self.check_prefix(prefix)
        return [key for key in await self._provider.list(checked) if key.startswith(checked)]

    async def purge(self, prefix: str | None = None) -> int:
        """
        Deletes every object under `prefix`, default the whole scope, and returns how many. Used when
        a project or an org is deleted. It removes what is there even when a key has an unexpected
        shape, because a leftover object is exactly what a purge exists to find.
        """
        checked = self.prefix if prefix is None else self.check_prefix(prefix)
        keys = await self.list(checked)
        await self._provider.delete_many(keys)
        return len(keys)


def _seq(seq: int) -> str:
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= MAX_SEQ:
        raise DomainError("bad_seq")
    return f"{seq:06d}"
