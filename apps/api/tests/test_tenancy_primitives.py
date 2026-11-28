"""Errors, ids and tokens: the small pieces every tenant-facing path is built from."""

import hashlib
import re

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from app.db import TenancyViolation
from app.db.migrations.m0001_init import _SLUG
from app.tenancy import errors, ids, tokens

SLUG = re.compile(_SLUG)


# --- errors ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cls", "status", "code"),
    [
        (errors.DomainError, 400, "bad_request"),
        (errors.Unauthenticated, 401, "unauthenticated"),
        (errors.Forbidden, 403, "forbidden"),
        (errors.NotFound, 404, "not_found"),
        (errors.Conflict, 409, "conflict"),
        (errors.Invalid, 422, "invalid"),
        (errors.RateLimited, 429, "rate_limited"),
    ],
)
def test_each_error_has_its_status_and_code(cls, status, code):
    exc = cls()
    assert (exc.status, exc.code, str(exc)) == (status, code, code)
    assert exc.headers == {}


def test_a_code_can_be_overridden_without_changing_the_status():
    exc = errors.NotFound("session_not_found")
    assert (exc.status, exc.code) == (404, "session_not_found")


def test_rate_limited_carries_retry_after_as_a_header():
    exc = errors.RateLimited("busy", retry_after=7)
    assert exc.headers == {"Retry-After": "7"}
    assert exc.retry_after == 7
    assert errors.RateLimited().headers == {}
    # Never a zero or negative wait.
    assert errors.RateLimited(retry_after=-3).headers == {"Retry-After": "1"}


def test_a_tenancy_violation_is_a_bug_and_never_a_domain_answer():
    """TenancyViolation ends as a 500 someone investigates; it must not be catchable as a 4xx."""
    assert not issubclass(TenancyViolation, errors.DomainError)
    assert not issubclass(errors.DomainError, TenancyViolation)


# --- ids -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", ["org", "prj", "usr", "ses", "mem", "inv", "key", "aud"])
def test_new_ids_are_prefixed_random_and_valid(prefix):
    made = {ids.new_id(prefix) for _ in range(500)}
    assert len(made) == 500
    assert all(re.fullmatch(rf"{prefix}_[0-9a-f]{{16}}", value) for value in made)
    assert all(ids.is_id(value) for value in made)


@pytest.mark.parametrize("value", ["org_1", "A", "a-b_c", "x" * 64, "0abc"])
def test_is_id_accepts_plain_ids(value):
    assert ids.is_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "a/b",
        "a b",
        "$ne",
        None,
        123,
        b"abc",
        "x" * 65,
        "abc\n",
        "-abc",
        "_abc",
        ".",
        "..",
        "a.b",
        "a\x00b",
    ],
)
def test_is_id_rejects_everything_else(value):
    assert not ids.is_id(value)


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Acme Corp", "acme-corp"),
        ("  --Hello__World!! ", "hello-world"),
        ("Zürich GmbH", "z-rich-gmbh"),
        ("!!", "org"),
        ("a", "a-org"),
        ("ab", "ab-org"),  # the shortest slug the validator accepts is 3 characters
        ("abc", "abc"),
        ("", "org"),
        ("日本", "org"),
    ],
)
def test_slugify_examples(name, slug):
    assert ids.slugify(name) == slug
    assert SLUG.fullmatch(slug)


def test_slugify_truncates_without_leaving_a_trailing_hyphen():
    slug = ids.slugify("a" * 39 + " b" * 20)
    assert len(slug) <= 40
    assert SLUG.fullmatch(slug)
    assert ids.slugify("a" * 40) == "a" * 40  # exactly the limit is kept whole
    assert ids.slugify("a" * 41) == "a" * 40


@given(st.text())
@example("ab")
@example("a" * 39 + " b")
def test_every_slug_satisfies_the_validator(name):
    slug = ids.slugify(name)
    assert SLUG.fullmatch(slug), slug


@given(st.text())
def test_a_suffixed_slug_still_satisfies_the_validator_and_differs(name):
    slug = ids.slugify(name)
    other = ids.with_suffix(slug)
    assert SLUG.fullmatch(other), other
    assert other != slug or len(slug) == 40


@pytest.mark.parametrize("length", range(3, 41))
def test_a_suffixed_slug_of_any_length_fits_and_never_doubles_the_hyphen(length):
    for slug in ("a" * length, ("ab-" * 20)[: length - 1] + "z"):
        assert SLUG.fullmatch(slug), slug  # positive control: these are valid slugs to begin with
        other = ids.with_suffix(slug)
        assert SLUG.fullmatch(other), other
        assert len(other) <= 40
        assert "--" not in other
        assert other.startswith(slug[: len(other) - 5].rstrip("-"))
        assert re.fullmatch(r"-[0-9a-f]{4}", other[-5:])


@pytest.mark.parametrize("length", range(36, 41))
def test_a_hyphen_left_at_the_cut_is_not_doubled_by_the_suffix(length):
    # The slug is cut after 35 characters to leave room for "-xxxx": put a hyphen at the cut.
    slug = "a" * 34 + "-" + "b" * (length - 35)
    assert SLUG.fullmatch(slug)  # positive control: a valid slug
    assert re.fullmatch(r"a{34}-[0-9a-f]{4}", ids.with_suffix(slug))


# --- tokens ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [tokens.DASHBOARD, tokens.SESSION, tokens.INVITE])
def test_tokens_have_their_kind_and_256_bits(kind):
    made = {tokens.new_token(kind) for _ in range(500)}
    assert len(made) == 500
    assert all(re.fullmatch(rf"{kind}_[A-Za-z0-9_-]{{43}}", token) for token in made)
    assert all(tokens.well_formed(kind, token) for token in made)


def test_a_token_is_only_well_formed_for_its_own_kind():
    token = tokens.new_token(tokens.SESSION)
    assert tokens.well_formed(tokens.SESSION, token)
    assert not tokens.well_formed(tokens.DASHBOARD, token)
    assert not tokens.well_formed(tokens.INVITE, token)


@pytest.mark.parametrize(
    "mangle",
    [
        lambda t: "",
        lambda t: t + "\n",
        lambda t: t + "x",
        lambda t: t[:-1],
        lambda t: " " + t,
        lambda t: t[:10] + "é" + t[11:],
        lambda t: t.replace("_", "/", 1),
        lambda t: t.replace("dbt_", "DBT_", 1),  # the kind prefix is case sensitive
        lambda t: None,
        lambda t: 12345,
        lambda t: t.encode(),
    ],
)
def test_malformed_tokens_are_turned_away_before_any_lookup(mangle):
    token = tokens.new_token(tokens.DASHBOARD)
    assert tokens.well_formed(tokens.DASHBOARD, token)  # positive control
    assert not tokens.well_formed(tokens.DASHBOARD, mangle(token))


def test_unknown_token_kinds_are_a_programming_error():
    with pytest.raises(ValueError, match="unknown token kind"):
        tokens.new_token("xyz")
    with pytest.raises(ValueError, match="unknown token kind"):
        tokens.well_formed("xyz", "xyz_whatever")


def test_hash_token_is_sha256_hex_and_deterministic():
    token = tokens.new_token(tokens.DASHBOARD)
    digest = tokens.hash_token(token)
    assert digest == hashlib.sha256(token.encode()).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert tokens.hash_token(token) == digest
    assert tokens.hash_token(token + "x") != digest


def test_public_keys_match_the_validator_and_are_unique():
    made = {tokens.new_public_key() for _ in range(500)}
    assert len(made) == 500
    assert all(re.fullmatch(r"pk_[A-Za-z0-9_-]{24}", key) for key in made)
    assert all(tokens.public_key_well_formed(key) for key in made)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "pk_",
        "pk_abc",
        "pk_" + "a" * 65,
        "pk_a b c d e f",
        "PK_abcdefgh",
        "pk_abcdefgh\n",
        None,
        7,
    ],
)
def test_malformed_public_keys_are_rejected(value):
    assert tokens.public_key_well_formed("pk_abcdef")  # positive control
    assert not tokens.public_key_well_formed(value)
