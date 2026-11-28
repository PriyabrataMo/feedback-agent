"""
Sealed secrets: a tenant's webhook secret is encrypted, bound to its project, and never leaks into an
error message.
"""

import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.config import Settings
from app.tenancy.secretbox import MAX_SECRET_BYTES, PREFIX, SecretBox, SecretError

CTX = "org_a/prj_a/sink"
SECRET = "whsec_4f9c1d7e2b"


@pytest.fixture
def keys():
    return [SecretBox.generate_key() for _ in range(3)]


@pytest.fixture
def box(keys):
    return SecretBox([keys[0]])


def reason(call) -> str:
    with pytest.raises(SecretError) as raised:
        call()
    return raised.value.reason


# --- sealing ---------------------------------------------------------------------------------------


def test_a_sealed_secret_opens_with_its_own_context(box):
    sealed = box.seal(SECRET, context=CTX)
    assert box.open(sealed, context=CTX) == SECRET


def test_the_sealed_form_fits_the_row_validator_and_hides_what_it_seals(box):
    sealed = box.seal(SECRET, context=CTX)
    assert sealed.startswith(PREFIX)
    assert re.match(r"^v[0-9]+:", sealed)  # the `sink.secret_enc` validator pattern
    assert len(sealed) <= 4096
    assert SECRET not in sealed
    assert "org_a" not in sealed


def test_sealing_twice_gives_different_ciphertext(box):
    assert box.seal(SECRET, context=CTX) != box.seal(SECRET, context=CTX)


LONGEST_CONTEXT = "org_" + "a" * 60 + "/prj_" + "b" * 59 + "/sink"  # two 64-char ids


@pytest.mark.parametrize(
    "secret",
    [
        "x" * MAX_SECRET_BYTES,
        "€" * (MAX_SECRET_BYTES // 3),  # multibyte: the byte cap, not the character count
        "é" * (MAX_SECRET_BYTES // 2),
        '"\\' * 200,  # JSON escapes double each of these
    ],
)
def test_the_largest_allowed_secrets_still_fit_the_row_validator(box, secret):
    assert len(secret.encode()) <= MAX_SECRET_BYTES  # positive control: these are inside the cap
    sealed = box.seal(secret, context=LONGEST_CONTEXT)
    assert len(sealed) <= 4096
    assert box.open(sealed, context=LONGEST_CONTEXT) == secret


@pytest.mark.parametrize(
    ("secret", "context", "expected"),
    [
        ("", CTX, "empty"),
        (None, CTX, "empty"),
        (5, CTX, "empty"),
        (SECRET, "", "empty"),
        (SECRET, None, "empty"),
        ("x" * (MAX_SECRET_BYTES + 1), CTX, "too_long"),
        ("€" * (MAX_SECRET_BYTES // 3 + 1), CTX, "too_long"),  # the limit is bytes, not characters
        # Inside the byte cap, but each control character becomes a 6-byte escape in the JSON: the
        # sealed value would be longer than the row validator allows, so it is refused up front.
        ("\x00" * 1000, CTX, "too_long"),
        ("ab\ud800cd", CTX, "malformed"),  # a lone surrogate is not text
        (SECRET, "org\udfff", "malformed"),
    ],
)
def test_seal_refuses_what_cannot_be_a_secret(box, secret, context, expected):
    assert reason(lambda: box.seal(secret, context=context)) == expected


def test_a_secret_full_of_escapes_is_fine_when_it_fits(box):
    secret = "\x00" * 100  # 600 bytes once escaped: well inside the validator
    assert box.open(box.seal(secret, context=CTX), context=CTX) == secret


# --- tenant binding --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "other",
    [
        "org_b/prj_a/sink",
        "org_a/prj_b/sink",
        "org_a/prj_a/other",
        "org_a/prj_a/sink ",
        "ORG_A/prj_a/sink",
        "",
    ],
)
def test_a_ciphertext_moved_to_another_context_does_not_open(box, other):
    sealed = box.seal(SECRET, context=CTX)
    assert box.open(sealed, context=CTX) == SECRET  # positive control
    assert reason(lambda: box.open(sealed, context=other)) == "wrong_context"


def test_a_context_that_is_not_a_string_never_opens_anything(box):
    sealed = box.seal(SECRET, context=CTX)
    for bad in (None, 5, b"org_a/prj_a/sink", ["org_a/prj_a/sink"]):
        assert reason(lambda bad=bad: box.open(sealed, context=bad)) == "wrong_context"


def text(max_size: int):
    """Any text but lone surrogates; sized so even all-control-character input seals within the cap."""
    return st.text(st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=max_size)


@settings(max_examples=150, deadline=None)
@given(secret=text(300), context=text(100), other=text(100))
def test_every_secret_roundtrips_and_only_in_its_own_context(secret, context, other):
    box = SecretBox([SecretBox.generate_key()])
    sealed = box.seal(secret, context=context)
    assert len(sealed) <= 4096
    assert box.open(sealed, context=context) == secret
    if other != context:
        assert reason(lambda: box.open(sealed, context=other)) == "wrong_context"


# --- tampering and malformed input -----------------------------------------------------------------


def test_a_modified_ciphertext_is_rejected(box):
    sealed = box.seal(SECRET, context=CTX)
    middle = len(sealed) // 2
    flipped = sealed[:middle] + ("A" if sealed[middle] != "A" else "B") + sealed[middle + 1 :]
    for bad in (
        flipped,
        sealed[:-4],
        sealed + "AAAA",
        sealed[:-1] + ("A" if sealed[-1] != "A" else "B"),
    ):
        assert reason(lambda bad=bad: box.open(bad, context=CTX)) == "undecryptable"


@pytest.mark.parametrize(
    ("bad", "expected"),
    [
        ("", "malformed"),
        ("v2:abc", "malformed"),
        ("abc", "malformed"),
        ("v1:é", "malformed"),
        (None, "malformed"),
        (5, "malformed"),
        (b"v1:abc", "malformed"),
        ("v1:", "undecryptable"),
        ("v1:" + "A" * 50, "undecryptable"),
        ("v1:" + "!" * 120, "undecryptable"),
    ],
)
def test_malformed_sealed_values_are_refused_cleanly(box, bad, expected):
    """Whatever is in a row, opening, resealing or checking it ends in a SecretError, never a crash."""
    assert reason(lambda: box.open(bad, context=CTX)) == expected
    assert reason(lambda: box.reseal(bad)) == expected
    assert reason(lambda: box.needs_rotation(bad)) == expected


def test_another_key_cannot_open_it(keys):
    sealed = SecretBox([keys[0]]).seal(SECRET, context=CTX)
    assert reason(lambda: SecretBox([keys[1]]).open(sealed, context=CTX)) == "undecryptable"


def test_errors_never_contain_the_secret_the_context_or_the_ciphertext(box, keys):
    sealed = box.seal(SECRET, context=CTX)
    failures = [
        lambda: box.open(sealed, context="org_b/prj_b/sink"),
        lambda: box.open(sealed[:-3] + "AAA", context=CTX),
        lambda: SecretBox([keys[1]]).open(sealed, context=CTX),
        lambda: box.seal("x" * (MAX_SECRET_BYTES + 1), context=CTX),
        lambda: SecretBox(["not-a-key"]),
    ]
    for call in failures:
        with pytest.raises(SecretError) as raised:
            call()
        text = f"{raised.value} {raised.value!r} {raised.value.args}"
        for forbidden in (
            SECRET,
            sealed,
            sealed[3:],
            "org_b/prj_b",
            "org_a/prj_a",
            keys[0],
            "not-a-key",
        ):
            assert forbidden not in text
        # No chained original exception in the traceback: it could quote the key or the token.
        assert raised.value.__cause__ is None
        assert raised.value.__context__ is None or raised.value.__suppress_context__


# --- key rotation ----------------------------------------------------------------------------------


def test_rotation_moves_a_secret_to_the_new_key_without_downtime(keys):
    old_key, new_key = keys[0], keys[1]
    sealed = SecretBox([old_key]).seal(SECRET, context=CTX)

    during = SecretBox([new_key, old_key])  # the new key seals, the old one still opens
    assert during.open(sealed, context=CTX) == SECRET
    assert during.needs_rotation(sealed)

    resealed = during.reseal(sealed)
    assert resealed != sealed
    assert resealed.startswith(PREFIX)
    assert not during.needs_rotation(resealed)

    after = SecretBox([new_key])  # the old key is retired
    assert after.open(resealed, context=CTX) == SECRET
    assert reason(lambda: after.open(sealed, context=CTX)) == "undecryptable"
    assert reason(lambda: SecretBox([old_key]).open(resealed, context=CTX)) == "undecryptable"


def test_resealing_keeps_the_tenant_binding(keys):
    during = SecretBox([keys[1], keys[0]])
    resealed = during.reseal(SecretBox([keys[0]]).seal(SECRET, context=CTX))
    assert during.open(resealed, context=CTX) == SECRET
    assert reason(lambda: during.open(resealed, context="org_b/prj_b/sink")) == "wrong_context"


def test_a_value_no_key_opens_is_an_error_during_rotation_not_a_yes(keys):
    stranger = SecretBox([keys[2]]).seal(SECRET, context=CTX)
    during = SecretBox([keys[1], keys[0]])
    assert reason(lambda: during.needs_rotation(stranger)) == "undecryptable"
    assert reason(lambda: during.reseal(stranger)) == "undecryptable"


def test_new_secrets_are_sealed_under_the_first_key_only(keys):
    both = SecretBox([keys[0], keys[1]])
    sealed = both.seal(SECRET, context=CTX)
    assert not both.needs_rotation(sealed)
    assert SecretBox([keys[0]]).open(sealed, context=CTX) == SECRET
    assert reason(lambda: SecretBox([keys[1]]).open(sealed, context=CTX)) == "undecryptable"


# --- configuration ---------------------------------------------------------------------------------


def test_a_box_needs_at_least_one_valid_key():
    assert reason(lambda: SecretBox([])) == "no_key"
    for bad in ("", "short", "not-a-key", "A" * 43 + "!", 12345):
        assert reason(lambda bad=bad: SecretBox([bad])) == "bad_key"
    assert SecretBox([SecretBox.generate_key()])  # positive control


def test_production_without_a_key_refuses_to_start():
    assert (
        reason(lambda: SecretBox.from_settings(Settings(environment="production")))
        == "secrets_key_required"
    )
    # A typo like "prod" is production too: fail closed.
    assert (
        reason(lambda: SecretBox.from_settings(Settings(environment="prod")))
        == "secrets_key_required"
    )


def test_production_with_a_key_works_and_reads_previous_keys(keys):
    cfg = Settings(
        environment="production",
        secrets_key=keys[0],
        secrets_key_previous=f" {keys[1]} , {keys[2]},, ",
    )
    box = SecretBox.from_settings(cfg)
    for key in keys:
        sealed = SecretBox([key]).seal(SECRET, context=CTX)
        assert box.open(sealed, context=CTX) == SECRET
    assert not box.needs_rotation(box.seal(SECRET, context=CTX))


def test_a_configured_key_that_is_invalid_is_an_error_even_in_development():
    cfg = Settings(environment="development", secrets_key="not-a-key")
    assert reason(lambda: SecretBox.from_settings(cfg)) == "bad_key"


def test_development_derives_a_stable_key_from_the_dev_secret():
    first = SecretBox.from_settings(Settings(dev_storage_secret="one"))
    again = SecretBox.from_settings(Settings(dev_storage_secret="one"))
    other = SecretBox.from_settings(Settings(dev_storage_secret="two"))
    sealed = first.seal(SECRET, context=CTX)
    assert again.open(sealed, context=CTX) == SECRET  # survives a restart
    assert reason(lambda: other.open(sealed, context=CTX)) == "undecryptable"


def test_generated_keys_are_valid_and_distinct():
    made = {SecretBox.generate_key() for _ in range(50)}
    assert len(made) == 50
    assert all(SecretBox([key]) for key in made)
