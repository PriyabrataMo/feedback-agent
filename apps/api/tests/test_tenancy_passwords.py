"""
Password hashing: correct, non-blocking, bounded, and the same cost for accounts that do not exist.

Most tests run with cheap scrypt parameters to stay fast. The few that matter for real cost (the
roundtrip, the database validator, the event loop staying free) use the production parameters.
"""

import asyncio
import hashlib
import re
import threading
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pymongo.errors import WriteError
from tenancy_kit import VALID_SCRYPT, user_doc

from app.tenancy import errors, passwords
from app.tenancy.passwords import PasswordHasher

GOOD = "correct horse battery staple"


@pytest.fixture
def cheap(monkeypatch):
    """N=1024, p=1: a few milliseconds per hash, same code paths."""
    monkeypatch.setattr(passwords, "N", 2**10)
    monkeypatch.setattr(passwords, "P", 1)
    passwords._dummy.cache_clear()
    yield
    passwords._dummy.cache_clear()


@pytest.fixture
def hasher():
    return PasswordHasher()


# --- real parameters -------------------------------------------------------------------------------


async def test_roundtrip_with_production_parameters(hasher):
    stored = await hasher.hash(GOOD)
    assert stored.startswith("scrypt$32768$8$3$")
    assert await hasher.verify(GOOD, stored)
    assert not await hasher.verify(GOOD + "!", stored)
    assert not passwords.needs_rehash(stored)


async def test_hashes_of_one_password_differ_because_of_the_salt(hasher, cheap):
    assert await hasher.hash(GOOD) != await hasher.hash(GOOD)


async def test_the_database_accepts_what_the_hasher_produces(hasher, raw, db):
    """The real `users` validator is the judge of the stored format."""
    stored = await hasher.hash(GOOD)
    await raw["users"].insert_one(user_doc("usr_hash", "hash@example.com", password_hash=stored))
    with pytest.raises(WriteError, match="Document failed validation"):  # the judge does judge
        await raw["users"].insert_one(user_doc("usr_bad", "bad@example.com", password_hash="plain"))


async def test_hashing_does_not_stall_the_event_loop(hasher):
    """A ~110 ms scrypt runs in a thread, so a ticker on the loop keeps ticking while it works."""
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.005)
            ticks += 1

    task = asyncio.create_task(ticker())
    try:
        started = time.perf_counter()
        await hasher.hash(GOOD)
        elapsed = time.perf_counter() - started
    finally:
        task.cancel()
    # The loop got a tick in for every ~5 ms of hashing, give or take a loaded CI machine.
    assert ticks >= max(3, int(elapsed / 0.005 / 4)), (ticks, elapsed)


# --- policy ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("short", "password_too_short"),
        ("123456789", "password_too_short"),
        ("x" * 129, "password_too_long"),
        ("x" * 2000, "password_too_long"),
        ("\ud800" * 12, "password_invalid"),
        ("long-enough-password\x00", "password_invalid"),  # a NUL is never part of a password
        ("long-enough\x00password", "password_invalid"),
        ("\x00" * 12, "password_invalid"),
        (None, "password_invalid"),
        (123456789012, "password_invalid"),
    ],
)
async def test_the_length_policy_refuses_with_a_code(hasher, cheap, password, code):
    with pytest.raises(errors.Invalid) as raised:
        await hasher.hash(password)
    assert raised.value.code == code
    assert raised.value.status == 422


@pytest.mark.parametrize("password", ["1234567890", "x" * 128, "pässwörd-ünïcode", "ﬁ" * 5])
async def test_the_boundaries_of_the_policy_are_accepted(hasher, cheap, password):
    assert await hasher.verify(password, await hasher.hash(password))


async def test_length_is_measured_after_normalisation(hasher, cheap):
    # Five "ﬁ" ligatures are five characters but NFKC makes them ten ("fi" x5): long enough.
    assert len("ﬁ" * 5) == 5
    await hasher.hash("ﬁ" * 5)
    # And 65 of them become 130, over the limit even though 65 < 128.
    with pytest.raises(errors.Invalid, match="password_too_long"):
        await hasher.hash("ﬁ" * 65)


async def test_equivalent_unicode_forms_are_the_same_password(hasher, cheap):
    stored = await hasher.hash("ﬁnal-passw0rd!")
    assert await hasher.verify("final-passw0rd!", stored)
    # NFC and NFD spellings of the same text.
    composed, decomposed = "café-au-lait", "café-au-lait"
    assert composed != decomposed
    assert await hasher.verify(decomposed, await hasher.hash(composed))


async def test_verification_is_exact_otherwise(hasher, cheap):
    stored = await hasher.hash(GOOD)
    assert await hasher.verify(GOOD, stored)  # positive control
    for wrong in [GOOD.upper(), GOOD + " ", " " + GOOD, GOOD[:-1], "", GOOD + "\x00"]:
        assert not await hasher.verify(wrong, stored)


def test_scrypt_itself_ignores_trailing_nul_bytes_which_is_why_a_nul_is_refused():
    """
    Positive control for the NUL rule: HMAC pads a short key with NULs, so the KDF cannot tell
    "pw" from "pw\\0". If this ever stops being true the NUL rule is merely stricter than needed.
    """
    salt = b"s" * 16

    def derive(secret: bytes) -> bytes:
        return hashlib.scrypt(secret, salt=salt, n=2**10, r=8, p=1, dklen=32)

    assert (
        derive(b"correct horse") == derive(b"correct horse\x00") == derive(b"correct horse\x00\x00")
    )
    assert derive(b"correct horse") != derive(b"correct horse ")  # other padding is not ignored


async def test_a_password_with_nul_bytes_never_verifies(hasher, cheap):
    stored = await hasher.hash(GOOD)
    for nuls in ("\x00", "\x00\x00", "\x00" * 20):
        assert not await hasher.verify(GOOD + nuls, stored)
    assert not await hasher.verify(GOOD[:10] + "\x00" + GOOD[10:], stored)
    # Not even against a hash that was made from a NUL password by some other route. The KDF cannot
    # tell that password from its plain spelling, so the plain spelling is the one that opens it.
    legacy = passwords._hash_sync("long-enough-password\x00")
    assert not await hasher.verify("long-enough-password\x00", legacy)
    assert await hasher.verify("long-enough-password", legacy)
    assert await hasher.verify(GOOD, stored)  # positive control: the right password still works


@settings(max_examples=200, deadline=None)
@given(
    before=st.text(max_size=100),
    after=st.text(max_size=100),
)
def test_policy_refuses_every_password_that_contains_a_nul(before, after):
    with pytest.raises(errors.Invalid) as raised:
        passwords.check_policy(before + "\x00" + after)
    assert raised.value.code == "password_invalid"


async def test_verify_never_refuses_a_short_password_it_just_says_no(hasher, cheap):
    """A stricter policy later must not lock existing users out: only `hash` enforces length."""
    stored = await hasher.hash("short-but-ok")
    assert await hasher.verify("short-but-ok", stored)
    assert not await hasher.verify("a", stored)


async def test_oversized_and_non_string_input_is_refused_without_hashing(
    hasher, cheap, monkeypatch
):
    calls = []
    monkeypatch.setattr(passwords, "_derive", lambda *a: calls.append(a) or b"x" * 32)
    for value in ["x" * 1025, None, 5, b"bytes"]:
        assert not await hasher.verify(value, VALID_SCRYPT)
    assert calls == []


async def test_a_lone_surrogate_verifies_false_rather_than_crashing(hasher, cheap):
    assert not await hasher.verify("\ud800" * 12, await hasher.hash(GOOD))


# --- unknown accounts and corrupt rows cost the same -----------------------------------------------


@pytest.fixture
def derive_spy(monkeypatch):
    """Records the parameters every scrypt call used, then runs it for real."""
    seen = []
    real = passwords._derive

    def spy(password, target):
        seen.append((target.n, target.r, target.p))
        return real(password, target)

    monkeypatch.setattr(passwords, "_derive", spy)
    return seen


async def test_an_unknown_account_does_the_same_work_as_a_real_one(hasher, cheap, derive_spy):
    stored = await hasher.hash(GOOD)
    derive_spy.clear()
    assert await hasher.verify(GOOD, stored)
    assert not await hasher.verify(GOOD, None)
    assert (
        derive_spy == [(2**10, 8, 1)] * 2
    )  # one scrypt each: no early return for the unknown email


async def test_the_unknown_account_answer_is_false_even_for_the_dummy_password(hasher, cheap):
    assert not await hasher.verify("dummy-password-not-a-real-user", None)


_SALT = "c2FsdHNhbHRzYWx0c2FsdA"
_DIGEST = "aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g"

MALFORMED = [
    "",
    "x",
    "scrypt$1$2$3",
    f"bcrypt${VALID_SCRYPT.split('$', 1)[1]}",
    "scrypt$3000$8$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # N not a power of 2
    "scrypt$2147483648$8$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # N huge
    "scrypt$1048576$16$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # 2 GiB
    "scrypt$16384$0$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # r = 0
    "scrypt$16384$8$0$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # p = 0
    "scrypt$16384$8$17$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # p too big
    "scrypt$"
    + "9" * 20
    + "$8$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",
    "scrypt$٣٢$8$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",
    # Each of the next rows is refused by exactly one rule, so none of them can hide another's gap.
    f"scrypt$512$8$1${_SALT}${_DIGEST}",  # N is a power of two but below the minimum
    f"scrypt$١٦٣٨٤$8$1${_SALT}${_DIGEST}",  # Arabic-Indic digits that int() reads as 16384
    f"scrypt$１６３８４$8$1${_SALT}${_DIGEST}",  # fullwidth digits that int() reads as 16384
    f"scrypt$16384$٨$1${_SALT}${_DIGEST}",  # the same trick on r
    f"scrypt$16384$8$١${_SALT}${_DIGEST}",  # and on p
    f"scrypt$²$8$1${_SALT}${_DIGEST}",  # "²".isdigit() is True and int("²") raises
    f"scrypt$16384$8$²${_SALT}${_DIGEST}",
    "scrypt$-16384$8$1$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",
    "scrypt$16384$8$1$not base64!$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",
    "scrypt$16384$8$1$c2FsdHNhbHRzYWx0c2FsdA$c2hvcnQ",  # digest too short
    "scrypt$16384$8$1$YQ$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g",  # salt too short
    VALID_SCRYPT + "$extra",
]


def test_the_well_formed_sample_is_actually_well_formed():
    """Positive control for MALFORMED: the unmangled sample parses."""
    assert passwords._parse(VALID_SCRYPT) is not None


@pytest.mark.parametrize("stored", MALFORMED)
async def test_a_corrupt_stored_hash_never_verifies_and_never_sets_the_cost(
    hasher, cheap, derive_spy, stored
):
    assert passwords._parse(stored) is None
    assert not await hasher.verify(GOOD, stored)
    assert passwords.needs_rehash(stored)
    # The row's parameters were not used: the work was done with today's.
    assert derive_spy == [(2**10, 8, 1)]


async def test_other_parameters_still_verify_and_are_flagged_for_rehash(hasher, cheap):
    """The parameters travel with the hash: a row made under another cost verifies, then upgrades."""
    salt = b"0123456789abcdef"
    digest = hashlib.scrypt(GOOD.encode(), salt=salt, n=2**11, r=8, p=1, dklen=32)
    other = f"scrypt$2048$8$1${passwords._b64(salt)}${passwords._b64(digest)}"
    assert re.fullmatch(r"scrypt\$2048\$8\$1\$[A-Za-z0-9_-]+\$[A-Za-z0-9_-]+", other)
    assert passwords._parse(other) is not None
    assert await hasher.verify(GOOD, other)
    assert not await hasher.verify(GOOD + "x", other)
    assert passwords.needs_rehash(other)  # today's cost (under `cheap`) is N=1024


def _row(password: str, *, n: int = 2**10, spelled: str | None = None) -> str:
    """A stored hash of `password` at cost `n`, optionally with N written some other way."""
    salt = b"0123456789abcdef"
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=8, p=1, dklen=32)
    return f"scrypt${spelled or n}$8$1${passwords._b64(salt)}${passwords._b64(digest)}"


async def test_a_row_below_the_minimum_cost_is_unreadable_even_for_the_right_password(
    hasher, cheap
):
    assert await hasher.verify(GOOD, _row(GOOD, n=passwords._MIN_N))  # positive control
    weak = _row(GOOD, n=passwords._MIN_N // 2)
    assert passwords._parse(weak) is None
    assert not await hasher.verify(GOOD, weak)
    assert passwords.needs_rehash(weak)


@pytest.mark.parametrize("digits", ["١٦٣٨٤", "１６３８４"])
async def test_a_row_whose_numbers_are_not_plain_digits_is_unreadable_even_for_the_right_password(
    hasher, cheap, digits
):
    assert int(digits) == 2**14  # positive control: Python itself reads these as 16384
    assert await hasher.verify(GOOD, _row(GOOD, n=2**14))
    spelled = _row(GOOD, n=2**14, spelled=digits)
    assert passwords._parse(spelled) is None
    assert not await hasher.verify(GOOD, spelled)
    assert passwords.needs_rehash(spelled)


def test_needs_rehash_follows_the_current_parameters(cheap):
    assert passwords.needs_rehash(VALID_SCRYPT)  # 16384/8/1 is not today's 1024/8/1
    fresh = passwords._hash_sync(GOOD)
    assert not passwords.needs_rehash(fresh)


# --- bounded concurrency ---------------------------------------------------------------------------


async def test_at_most_the_configured_number_of_hashes_run_at_once(cheap, monkeypatch):
    lock = threading.Lock()
    running = peak = 0

    def slow(password, target):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return b"x" * 32

    monkeypatch.setattr(passwords, "_derive", slow)
    limited = PasswordHasher(concurrency=2, max_in_flight=100)
    results = await asyncio.gather(*(limited.verify(GOOD, VALID_SCRYPT) for _ in range(8)))
    assert results == [False] * 8
    assert peak == 2


async def test_a_flood_is_shed_with_busy_instead_of_queueing_forever(cheap, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(passwords, "_derive", lambda *a: release.wait(10) and b"x" * 32)
    small = PasswordHasher(concurrency=1, max_in_flight=3)

    tasks = [asyncio.create_task(small.verify(GOOD, VALID_SCRYPT)) for _ in range(3)]
    for _ in range(100):
        if small._in_flight == 3:
            break
        await asyncio.sleep(0.01)
    assert small._in_flight == 3

    with pytest.raises(errors.RateLimited) as raised:
        await small.verify(GOOD, VALID_SCRYPT)
    assert (raised.value.status, raised.value.code) == (429, "busy")
    assert raised.value.headers == {"Retry-After": "1"}
    with pytest.raises(errors.RateLimited):
        await small.hash(GOOD)

    release.set()
    assert await asyncio.gather(*tasks) == [False] * 3
    assert small._in_flight == 0
    assert not await small.verify(GOOD, VALID_SCRYPT)  # room again


async def test_the_in_flight_count_is_released_when_hashing_fails(cheap, monkeypatch):
    def boom(*_args):
        raise RuntimeError("scrypt failed")

    monkeypatch.setattr(passwords, "_derive", boom)
    one = PasswordHasher(concurrency=1, max_in_flight=1)
    for _ in range(3):  # would be RateLimited on the second try if the slot leaked
        with pytest.raises(RuntimeError, match="scrypt failed"):
            await one.verify(GOOD, VALID_SCRYPT)
    assert one._in_flight == 0


@pytest.mark.parametrize(("concurrency", "in_flight"), [(0, 5), (-1, 5), (3, 2)])
def test_the_limits_must_make_sense(concurrency, in_flight):
    with pytest.raises(ValueError, match="1 <= concurrency <= max_in_flight"):
        PasswordHasher(concurrency=concurrency, max_in_flight=in_flight)
