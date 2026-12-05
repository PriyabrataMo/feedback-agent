"""
The per-token rate limiter: a token bucket with a burst of `per_minute`, refilled evenly. Time is a fake clock, so
every figure here is exact.
"""

import pytest

from app.ratelimit import RateLimiter


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def limiter(per_minute: int, clock: Clock, **kw: int) -> RateLimiter:
    return RateLimiter(per_minute, monotonic=clock, **kw)


def test_a_burst_up_to_the_limit_then_refusal_with_the_wait():
    clock = Clock()
    bucket = limiter(60, clock)  # one request a second
    answers = [bucket.hit("a") for _ in range(61)]
    assert all(a.allowed for a in answers[:60])
    assert [a.remaining for a in answers[:3]] == [59, 58, 57] and answers[59].remaining == 0
    refused = answers[60]
    assert not refused.allowed and refused.remaining == 0
    assert refused.retry_after == 1 and refused.limit == 60


def test_it_refills_evenly_not_all_at_once():
    clock = Clock()
    bucket = limiter(60, clock)
    for _ in range(60):
        bucket.hit("a")
    assert not bucket.hit("a").allowed
    clock.now += 0.5
    assert not bucket.hit("a").allowed  # half a token is not a request
    clock.now += 0.5
    assert bucket.hit("a").allowed
    assert not bucket.hit("a").allowed
    clock.now += 10
    assert [bucket.hit("a").allowed for _ in range(11)] == [True] * 10 + [False]


def test_idle_time_never_banks_more_than_the_burst():
    clock = Clock()
    bucket = limiter(5, clock)
    bucket.hit("a")
    clock.now += 3600
    assert [bucket.hit("a").allowed for _ in range(6)] == [True] * 5 + [False]


def test_retry_after_and_reset_are_whole_seconds_that_are_enough():
    clock = Clock()
    bucket = limiter(3, clock)  # one request every 20 s
    for _ in range(3):
        bucket.hit("a")
    refused = bucket.hit("a")
    assert refused.retry_after == 20 and refused.reset == 60
    clock.now += refused.retry_after
    after = bucket.hit("a")
    assert after.allowed and after.reset == 60 - 0  # used the token it waited for: empty again
    assert bucket.hit("a").retry_after >= 1


def test_every_key_has_its_own_bucket():
    clock = Clock()
    bucket = limiter(2, clock)
    assert [bucket.hit("a").allowed for _ in range(3)] == [True, True, False]
    assert [bucket.hit("b").allowed for _ in range(3)] == [True, True, False]


def test_the_headers_say_where_the_caller_stands():
    clock = Clock()
    bucket = limiter(120, clock)
    headers = bucket.hit("a").headers()
    assert headers == {
        "RateLimit-Limit": "120",
        "RateLimit-Remaining": "119",
        "RateLimit-Reset": "1",
    }


@pytest.mark.parametrize("configured", [0, -5])
def test_a_nonsense_limit_still_allows_one_request_a_minute(configured: int):
    clock = Clock()
    bucket = limiter(configured, clock)
    assert bucket.limit == 1
    assert bucket.hit("a").allowed and not bucket.hit("a").allowed


def test_memory_is_bounded_idle_buckets_are_forgotten_and_a_flood_drops_the_fullest():
    clock = Clock()
    bucket = limiter(10, clock, max_keys=4)
    for key in "abcd":
        bucket.hit(key)  # four busy buckets, one token down each
    assert len(bucket._buckets) == 4
    clock.now += 60  # all four have refilled, so they carry no information
    bucket.hit("e")
    assert set(bucket._buckets) == {"e"}
    for key in "fgh":
        bucket.hit(key)  # `e` is still one token down, so nothing is idle
    assert len(bucket._buckets) == 4
    bucket.hit("i")  # a fifth live bucket: the table never grows past its size
    assert len(bucket._buckets) <= 4 and "i" in bucket._buckets
    assert bucket.hit("i").allowed


def test_a_flood_of_new_keys_does_not_give_an_exhausted_client_a_fresh_bucket():
    clock = Clock()
    bucket = limiter(5, clock, max_keys=100)
    for _ in range(5):
        bucket.hit("abuser")
    assert not bucket.hit("abuser").allowed
    for n in range(10_000):  # one hit from each /64 of a /48: every bucket stays live
        bucket.hit(f"2001:db8:0:{n:x}::/64")
        assert len(bucket._buckets) <= 100
    assert not bucket.hit("abuser").allowed
