"""
A token bucket per key, in process: `per_minute` requests of burst, refilled evenly. It protects the API from
one runaway credential (an agent in a loop), not from a flood of strangers: callers hit it only after the
credential has been verified, so the table is bounded by the number of live tokens.

One API process per environment means this limit is exact there; behind several processes each would
allow its own `per_minute`.
"""

import ipaddress
import math
import time
from collections.abc import Callable
from dataclasses import dataclass


def address_key(host: str) -> str:
    """
    What a client address is limited under. An IPv6 address stands for its /64, the smallest network one
    subscriber is given, so rotating through the addresses inside it buys nothing. An IPv4-mapped IPv6 address
    is its IPv4 address. Anything else (an empty host included) is its own key.
    """
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip)


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset: int  # whole seconds until the bucket is full again
    retry_after: int  # whole seconds until one more request is allowed (0 when this one was)

    def headers(self) -> dict[str, str]:
        return {
            "RateLimit-Limit": str(self.limit),
            "RateLimit-Remaining": str(self.remaining),
            "RateLimit-Reset": str(self.reset),
        }


class RateLimiter:
    def __init__(
        self,
        per_minute: int,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ):
        self.limit = max(1, per_minute)
        self._rate = self.limit / 60.0
        self._monotonic = monotonic
        self._max_keys = max_keys
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last refill)

    def _refilled(self, key: str, now: float) -> float:
        tokens, at = self._buckets.get(key, (float(self.limit), now))
        return min(float(self.limit), tokens + (now - at) * self._rate)

    def _decision(self, tokens: float, allowed: bool) -> Decision:
        return Decision(
            allowed=allowed,
            limit=self.limit,
            remaining=int(tokens),
            reset=math.ceil((self.limit - tokens) / self._rate),
            retry_after=0 if allowed else max(1, math.ceil((1.0 - tokens) / self._rate)),
        )

    def hit(self, key: str) -> Decision:
        now = self._monotonic()
        tokens = self._refilled(key, now)
        allowed = tokens >= 1.0
        if allowed:
            tokens -= 1.0
        if key not in self._buckets and len(self._buckets) >= self._max_keys:
            self._forget_idle(now)
        self._buckets[key] = (tokens, now)
        return self._decision(tokens, allowed)

    def peek(self, key: str) -> Decision:
        """Where the bucket stands, without spending a request: for answers that cost nothing."""
        tokens = self._refilled(key, self._monotonic())
        return self._decision(tokens, tokens >= 1.0)

    def _forget_idle(self, now: float) -> None:
        """Drop buckets that have refilled completely: forgetting them changes nothing."""
        full = float(self.limit)
        self._buckets = {
            key: state
            for key, state in self._buckets.items()
            if state[0] + (now - state[1]) * self._rate < full
        }
        if len(self._buckets) >= self._max_keys:
            self._buckets.clear()  # more live tokens than the table holds: start over, never grow
