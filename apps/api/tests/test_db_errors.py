"""
How the data layer turns the driver's failures into its own (app/db/scoped.py: `translate_errors`
and `retry_upsert_race`).

Nothing outside app/db imports pymongo, so every failure a caller sees is one of ours. The server's
duplicate-key and validation errors quote the offending document, which can belong to another
tenant: they must leave without the original attached, or a row's contents reach a log line through
`__cause__`. These are unit tests. The driver's exceptions are built by hand, so no server is needed.
"""

import pytest
from pymongo.errors import (
    AutoReconnect,
    DuplicateKeyError,
    ExecutionTimeout,
    NetworkTimeout,
    NotPrimaryError,
    OperationFailure,
    ServerSelectionTimeoutError,
    WriteError,
)

from app.db import DuplicateKey, SchemaViolation, TenancyViolation, Unavailable
from app.db.scoped import retry_upsert_race, translate_errors

SECRET = "hunter2@example.com"
TRANSIENT_LABEL = "TransientTransactionError"  # MongoDB's name for it, spelled out on purpose


def through[E: BaseException](
    error: BaseException, expected: type[E], collection: str = "users"
) -> E:
    """What `translate_errors` lets out when the driver raises `error` inside it."""
    with pytest.raises(expected) as seen:
        with translate_errors(collection):
            raise error
    return seen.value


def quoting_the_row(index: str | None = "email_lc_unique") -> DuplicateKeyError:
    """A duplicate-key error worded the way the server words it: it echoes the conflicting value."""
    where = f" index: {index} dup key" if index else ""
    message = f'E11000 duplicate key error collection: db.users{where}: {{ email_lc: "{SECRET}" }}'
    return DuplicateKeyError(message, 11000, {})


def without_the_original(error: BaseException) -> bool:
    """`raise ... from None`: nothing is chained, and the implicit context is hidden too."""
    return error.__cause__ is None and error.__suppress_context__ is True


# --- translate_errors -----------------------------------------------------------------------------


def test_a_duplicate_key_becomes_ours_with_the_index_and_without_the_value() -> None:
    error = through(quoting_the_row(), DuplicateKey, "users")
    assert (error.collection, error.index) == ("users", "email_lc_unique")
    assert SECRET not in str(error)
    assert without_the_original(error)


def test_a_duplicate_key_whose_index_cannot_be_read_still_becomes_ours() -> None:
    error = through(quoting_the_row(index=None), DuplicateKey, "users")
    assert error.index is None
    assert SECRET not in str(error)
    assert without_the_original(error)


def test_a_failed_validation_becomes_ours_and_carries_no_row() -> None:
    original = WriteError("Document failed validation", 121, {"errInfo": {"row": SECRET}})
    error = through(original, SchemaViolation, "memberships")
    assert error.collection == "memberships"
    assert SECRET not in str(error)
    assert without_the_original(error)


@pytest.mark.parametrize("code", [None, 2, 64, 120, 122, 11000])
def test_any_other_write_error_is_raised_as_it_was(code: int | None) -> None:
    original = WriteError("something else", code, {})
    assert through(original, WriteError) is original  # the very object, not a translation of it


@pytest.mark.parametrize(
    "kind", [AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError, NotPrimaryError]
)
def test_a_lost_connection_becomes_unavailable_and_names_what_happened(
    kind: type[AutoReconnect],
) -> None:
    original = kind("connection to db.internal:27017 closed")
    error = through(original, Unavailable)
    assert str(error) == f"MongoDB is unavailable ({kind.__name__})"
    assert error.__cause__ is original  # kept for the operator: it names hosts, never rows


def test_a_transient_failure_is_left_intact_for_the_transaction_to_retry() -> None:
    original = AutoReconnect("primary stepped down", {"errorLabels": [TRANSIENT_LABEL]})
    assert original.has_error_label(TRANSIENT_LABEL)  # the control: the label really is there
    assert through(original, AutoReconnect) is original
    # and the same class without the label is the failure it is translated from
    assert through(AutoReconnect("primary stepped down"), Unavailable)


def test_a_query_cut_off_by_the_server_becomes_unavailable() -> None:
    original = ExecutionTimeout("operation exceeded time limit", 50, {})
    error = through(original, Unavailable)
    assert "time limit" in str(error)
    assert error.__cause__ is original


def test_everything_else_passes_through_and_a_clean_block_is_untouched() -> None:
    for original in (ValueError("x"), KeyError("k"), OperationFailure("boom", 2, {})):
        assert through(original, type(original)) is original
    ran = []
    with translate_errors("users"):
        ran.append(True)
    assert ran == [True]


# --- retry_upsert_race ----------------------------------------------------------------------------


class Flaky:
    """A coroutine factory that fails with each of `errors` in turn, then returns "done"."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "done"


@pytest.mark.parametrize("upsert", [True, False])
async def test_a_call_that_succeeds_is_not_repeated(upsert: bool) -> None:
    run = Flaky()
    assert await retry_upsert_race(run, upsert) == "done"
    assert run.calls == 1


async def test_a_lost_upsert_race_is_run_once_more() -> None:
    run = Flaky(DuplicateKey("usage_counters", "_id_"))
    assert await retry_upsert_race(run, True) == "done"
    assert run.calls == 2


async def test_a_second_duplicate_key_is_left_for_the_caller() -> None:
    first, second = DuplicateKey("usage_counters", "_id_"), DuplicateKey("usage_counters", "_id_")
    run = Flaky(first, second)
    with pytest.raises(DuplicateKey) as seen:
        await retry_upsert_race(run, True)
    assert seen.value is second
    assert run.calls == 2  # one more try, not a loop


async def test_without_an_upsert_a_duplicate_key_is_not_retried() -> None:
    error = DuplicateKey("projects", "org_slug_unique")
    run = Flaky(error)
    with pytest.raises(DuplicateKey) as seen:
        await retry_upsert_race(run, False)
    assert seen.value is error
    assert run.calls == 1


@pytest.mark.parametrize("upsert", [True, False])
async def test_only_a_duplicate_key_is_retried(upsert: bool) -> None:
    for error in (
        Unavailable("down"),
        SchemaViolation("sessions"),
        TenancyViolation("nope"),
        ValueError("x"),
    ):
        run = Flaky(error)
        with pytest.raises(type(error)) as seen:
            await retry_upsert_race(run, upsert)
        assert seen.value is error
        assert run.calls == 1
