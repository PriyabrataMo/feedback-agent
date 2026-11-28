"""
Dashboard passwords: scrypt, run off the event loop, with a ceiling on how many run at once.

The cost is OWASP's 32 MiB setting (N=2**15, r=8, p=3): about 110 ms and 32 MiB per hash. A login
flood therefore cannot take the API down by memory: `PasswordHasher` lets `concurrency` hashes run
(default 4, so 128 MiB at most), queues a bounded number behind them and answers the rest with
RateLimited. A hash costs a thread, not the event loop, so health checks and the SDK keep answering
while someone hammers the login route.

A stored hash is `scrypt$N$r$p$salt$digest` (salt and digest base64url, no padding), which is what the
`users.password_hash` validator accepts. The parameters travel with the hash, so raising the cost later
only needs `needs_rehash` and a re-hash at the next successful login.
"""

import asyncio
import base64
import hashlib
import hmac
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Final

from .errors import Invalid, RateLimited

SCHEME: Final = "scrypt"
N: Final = 2**15
R: Final = 8
P: Final = 3
SALT_BYTES: Final = 16
DIGEST_BYTES: Final = 32

MIN_LENGTH: Final = 10
MAX_LENGTH: Final = 128
# Input longer than this is not a password; it is refused without hashing it.
HARD_INPUT_LIMIT: Final = 1024

MAX_CONCURRENT: Final = 4
MAX_IN_FLIGHT: Final = 64

# Bounds a stored hash must satisfy before it is trusted: a corrupt or hostile row must not be able
# to make the API allocate gigabytes. The memory cap bounds N * r, so N needs no ceiling of its own.
_MIN_N: Final = 2**10
_MAX_R: Final = 16
_MAX_P: Final = 16
_MAX_MEMORY: Final = 128 * 1024 * 1024
_B64: Final = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True, slots=True)
class _Hash:
    n: int
    r: int
    p: int
    salt: bytes
    digest: bytes


def _memory(n: int, r: int) -> int:
    return 128 * r * (n + 2)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes | None:
    if not _B64.fullmatch(text):
        return None
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _decimal(text: str) -> int | None:
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 9 else None


def _parse(stored: str) -> _Hash | None:
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != SCHEME:
        return None
    n, r, p = _decimal(parts[1]), _decimal(parts[2]), _decimal(parts[3])
    salt, digest = _unb64(parts[4]), _unb64(parts[5])
    if n is None or r is None or p is None or salt is None or digest is None:
        return None
    if n < _MIN_N or n & (n - 1):
        return None
    if not (1 <= r <= _MAX_R) or not (1 <= p <= _MAX_P) or _memory(n, r) > _MAX_MEMORY:
        return None
    if not (8 <= len(salt) <= 64) or len(digest) != DIGEST_BYTES:
        return None
    return _Hash(n, r, p, salt, digest)


# PBKDF2, and so scrypt, keys HMAC with the password, and HMAC pads a key shorter than its 64-byte block
# with NULs: "pw" and "pw\0" derive the same key. So a NUL is never part of a password, which keeps
# "only the exact password verifies" true.
_NUL: Final = b"\x00"


def _encode(password: str) -> bytes:
    return unicodedata.normalize("NFKC", password).encode("utf-8")


def _derive(password: bytes, target: _Hash) -> bytes:
    return hashlib.scrypt(
        password,
        salt=target.salt,
        n=target.n,
        r=target.r,
        p=target.p,
        maxmem=_memory(target.n, target.r) + (1 << 20),
        dklen=DIGEST_BYTES,
    )


@cache
def _dummy() -> _Hash:
    """What an unknown account is checked against, so it costs as much as a real one."""
    return _Hash(N, R, P, os.urandom(SALT_BYTES), os.urandom(DIGEST_BYTES))


def check_policy(password: str) -> None:
    """Raises Invalid with a code the dashboard can show: password_too_short, _too_long, _invalid."""
    if not isinstance(password, str):
        raise Invalid("password_invalid")
    if len(password) > HARD_INPUT_LIMIT:
        raise Invalid("password_too_long")
    normalised = unicodedata.normalize("NFKC", password)
    try:
        encoded = normalised.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate: JSON can carry one, UTF-8 cannot
        raise Invalid("password_invalid") from None
    if _NUL in encoded:
        raise Invalid("password_invalid")
    if len(normalised) < MIN_LENGTH:
        raise Invalid("password_too_short")
    if len(normalised) > MAX_LENGTH:
        raise Invalid("password_too_long")


def _hash_sync(password: str) -> str:
    salt = os.urandom(SALT_BYTES)
    target = _Hash(N, R, P, salt, b"")
    digest = _derive(_encode(password), target)
    return f"{SCHEME}${N}${R}${P}${_b64(salt)}${_b64(digest)}"


def _verify_sync(password: str, stored: str | None) -> bool:
    parsed = _parse(stored) if stored is not None else None
    target = parsed or _dummy()
    try:
        secret = _encode(password)
    except UnicodeEncodeError:
        return False
    candidate = _derive(secret, target)
    # The comparison always runs; `parsed` and the NUL rule decide the answer afterwards.
    matched = hmac.compare_digest(candidate, target.digest)
    return matched and parsed is not None and _NUL not in secret


def needs_rehash(stored: str) -> bool:
    """True when the stored hash is unreadable or was made with other parameters than today's."""
    parsed = _parse(stored)
    return parsed is None or (parsed.n, parsed.r, parsed.p) != (N, R, P)


class PasswordHasher:
    """
    Create one per application and keep it on `app.state`. It holds the concurrency gate, which belongs
    to one event loop, so do not share an instance between loops.
    """

    def __init__(self, *, concurrency: int = MAX_CONCURRENT, max_in_flight: int = MAX_IN_FLIGHT):
        if concurrency < 1 or max_in_flight < concurrency:
            raise ValueError("need 1 <= concurrency <= max_in_flight")
        self._gate = asyncio.Semaphore(concurrency)
        self._max_in_flight = max_in_flight
        self._in_flight = 0

    async def _run[T](self, fn: Callable[..., T], *args: object) -> T:
        if self._in_flight >= self._max_in_flight:
            raise RateLimited("busy", retry_after=1)
        self._in_flight += 1
        try:
            async with self._gate:
                return await asyncio.to_thread(fn, *args)
        finally:
            self._in_flight -= 1

    async def hash(self, password: str) -> str:
        """Enforces the length policy, then hashes. Raises Invalid or RateLimited."""
        check_policy(password)
        return await self._run(_hash_sync, password)

    async def verify(self, password: str, stored: str | None) -> bool:
        """
        True only for the right password of an existing account. Pass `stored=None` for an account that
        does not exist: the same work is done and the answer is False, so response time does not reveal
        which emails are registered. No length minimum applies here, so a stricter policy later cannot
        lock out an existing user.
        """
        if not isinstance(password, str) or len(password) > HARD_INPUT_LIMIT:
            return False
        return await self._run(_verify_sync, password, stored)
