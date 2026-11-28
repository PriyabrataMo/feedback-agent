"""
The limits module (app/tenancy/limits.py) and the media-type rule (app/tenancy/media.py).

Both decide what a pilot's page or an org admin is allowed to ask for, so each rejection is paired with
an acceptance next to it: a rule that rejects everything would pass a test that only looks for refusals.
These are unit tests. The one cross-check against the database schema reads the migration's own steps.
"""

import dataclasses
import re
from pathlib import Path
from typing import Any

import pytest

from app.db.ddl import CreateCollection
from app.db.migrations import m0001_init
from app.tenancy import Invalid, limits
from app.tenancy.limits import (
    CEILINGS,
    DEFAULT_LIMITS,
    FLOORS,
    LIMIT_KEYS,
    check_limits_patch,
    effective_limits,
)
from app.tenancy.media import MEDIA_TYPES, media_extension
from app.tenancy.storage import MAX_SEQ, MEDIA_EXTENSIONS

# --- the table itself -----------------------------------------------------------------------------


def stored_limit_schema() -> dict[str, Any]:
    """`projects.limits.properties` exactly as the migration declares it."""
    for step in m0001_init.STEPS:
        if isinstance(step, CreateCollection) and step.name == "projects":
            schema = step.validator["$jsonSchema"]
            return dict(schema["properties"]["limits"]["properties"])
    raise AssertionError("the migration declares no projects collection")


def test_the_names_are_the_ones_the_database_validates() -> None:
    assert set(LIMIT_KEYS) == set(
        stored_limit_schema()
    )  # a renamed key would be silently unchecked


def test_every_default_sits_inside_the_range() -> None:
    for name in LIMIT_KEYS:
        assert getattr(FLOORS, name) <= getattr(DEFAULT_LIMITS, name) <= getattr(CEILINGS, name)


def test_the_range_agrees_with_what_the_database_would_accept() -> None:
    """The platform may be stricter than the validator, never looser: a floor below its minimum is a lie."""
    schema = stored_limit_schema()
    for name in LIMIT_KEYS:
        assert getattr(FLOORS, name) >= schema[name]["minimum"]


def test_the_defaults_are_the_documented_ones() -> None:
    assert DEFAULT_LIMITS.to_doc() == {
        "max_session_seconds": 180,
        "max_sessions_per_hour": 30,
        "max_sessions_per_month": 1000,
        "max_sessions_per_ip_hour": 10,
    }


def test_limits_are_immutable() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        DEFAULT_LIMITS.max_session_seconds = 1  # type: ignore[misc]


def test_a_session_at_the_ceiling_fits_inside_the_per_session_budgets() -> None:
    """The SDK sends a chunk and a segment every 5 s and asks for a chunk's URL up to 3 times."""
    seconds = CEILINGS.max_session_seconds + limits.GRACE_SECONDS
    chunks = seconds // 5 + 1
    assert chunks * 3 <= limits.SESSION_MAX_MEDIA_URLS
    assert chunks <= limits.SESSION_MAX_EVENT_SEGMENTS
    assert limits.MAX_EVENTS_BODY_BYTES <= limits.SESSION_MAX_EVENT_BYTES  # room for a full segment
    assert limits.MAX_ROUTE_SEQ < MAX_SEQ  # the route is stricter than what a storage key can hold


def test_a_caller_who_has_proven_nothing_may_send_the_least_it_can_use() -> None:
    """
    A /end with no credential headers is parsed before the caller is known. Its cap sits above the small
    bodies, so a real beacon fits, and below the authenticated /end, or it would not be a lower cap.
    """
    assert limits.MAX_SMALL_BODY_BYTES < limits.MAX_BEACON_BODY_BYTES < limits.MAX_END_BODY_BYTES
    assert (
        limits.MAX_BEACON_BODY_BYTES <= 64 * 1024
    )  # browsers send no more in a beacon or keepalive


SDK_BEACON = Path(__file__).resolve().parents[3] / "packages" / "sdk" / "src" / "beacon.ts"


def test_the_sdks_beacon_fits_inside_the_servers_cap() -> None:
    """A beacon over the server's cap would be answered 413 and the report would be lost on unload."""
    if not SDK_BEACON.parent.parent.is_dir():
        pytest.skip("packages/sdk is not part of this checkout")
    declared = re.search(r"export const BEACON_MAX_BYTES = ([0-9_]+);", SDK_BEACON.read_text())
    assert declared, "beacon.ts no longer declares BEACON_MAX_BYTES: update this test with it"
    sdk_max = int(declared.group(1).replace("_", ""))
    assert 0 < sdk_max <= limits.MAX_BEACON_BODY_BYTES


# --- effective_limits: lenient, and never opens a gate ---------------------------------------------


@pytest.mark.parametrize("stored", [None, {}, [], "limits", 7, 1.5, True, ()])
def test_nothing_usable_stored_means_the_defaults(stored: object) -> None:
    assert effective_limits(stored) == DEFAULT_LIMITS


def test_a_partial_document_keeps_what_it_says_and_defaults_the_rest() -> None:
    got = effective_limits({"max_sessions_per_hour": 5})
    assert got == dataclasses.replace(DEFAULT_LIMITS, max_sessions_per_hour=5)


def test_a_full_document_is_used_as_stored() -> None:
    stored = {
        "max_session_seconds": 90,
        "max_sessions_per_hour": 7,
        "max_sessions_per_month": 70,
        "max_sessions_per_ip_hour": 3,
    }
    assert effective_limits(stored).to_doc() == stored


def test_unknown_keys_are_ignored() -> None:
    got = effective_limits({"max_sessions_per_hour": 9, "unlimited": True, "$where": "1", "": 1})
    assert got == dataclasses.replace(DEFAULT_LIMITS, max_sessions_per_hour=9)


@pytest.mark.parametrize(
    "junk", [None, True, False, 12.0, 12.5, "12", [12], {"v": 12}, float("nan")]
)
def test_a_value_that_is_not_a_whole_number_falls_back_to_the_default(junk: object) -> None:
    for name in LIMIT_KEYS:
        got = effective_limits({name: junk})
        assert getattr(got, name) == getattr(DEFAULT_LIMITS, name), (name, junk)


def test_booleans_are_not_numbers() -> None:
    """True == 1 in Python, so without the exact-type check `True` would read as one session an hour."""
    assert effective_limits({"max_sessions_per_hour": True}).max_sessions_per_hour == 30
    assert effective_limits({"max_sessions_per_hour": False}).max_sessions_per_hour == 30


@pytest.mark.parametrize("name", LIMIT_KEYS)
def test_a_value_above_the_ceiling_is_pulled_down_to_it(name: str) -> None:
    ceiling = getattr(CEILINGS, name)
    assert getattr(effective_limits({name: ceiling + 1}), name) == ceiling
    assert getattr(effective_limits({name: 10**12}), name) == ceiling
    assert getattr(effective_limits({name: ceiling}), name) == ceiling  # the control: at it is kept


@pytest.mark.parametrize("name", LIMIT_KEYS)
def test_a_value_below_the_floor_is_raised_to_it(name: str) -> None:
    floor = getattr(FLOORS, name)
    assert getattr(effective_limits({name: floor - 1}), name) == floor
    assert getattr(effective_limits({name: -(10**12)}), name) == floor
    assert getattr(effective_limits({name: floor}), name) == floor


@pytest.mark.parametrize("name", [k for k in LIMIT_KEYS if k != "max_session_seconds"])
def test_zero_means_none_allowed_not_unlimited(name: str) -> None:
    assert getattr(effective_limits({name: 0}), name) == 0


def test_a_corrupt_negative_count_closes_the_gate() -> None:
    assert effective_limits({"max_sessions_per_hour": -5}).max_sessions_per_hour == 0


def test_the_result_is_a_fresh_value_that_cannot_change_the_defaults() -> None:
    got = effective_limits({"max_sessions_per_hour": 2})
    assert got is not DEFAULT_LIMITS
    assert DEFAULT_LIMITS.max_sessions_per_hour == 30


# --- check_limits_patch: strict ----------------------------------------------------------------------


def test_a_valid_patch_comes_back_as_asked() -> None:
    assert check_limits_patch({"max_session_seconds": 120}) == {"max_session_seconds": 120}
    patch = {name: getattr(CEILINGS, name) for name in LIMIT_KEYS}
    assert check_limits_patch(patch) == patch
    patch = {name: getattr(FLOORS, name) for name in LIMIT_KEYS}
    assert check_limits_patch(patch) == patch


def test_an_empty_patch_is_valid_and_changes_nothing() -> None:
    assert check_limits_patch({}) == {}


def test_a_patch_is_a_copy() -> None:
    asked = {"max_sessions_per_hour": 4}
    got = check_limits_patch(asked)
    got["max_sessions_per_hour"] = 99
    assert asked == {"max_sessions_per_hour": 4}


@pytest.mark.parametrize("not_a_mapping", [None, [], [("max_session_seconds", 60)], "x", 1, True])
def test_a_patch_must_be_a_mapping(not_a_mapping: object) -> None:
    with pytest.raises(Invalid) as seen:
        check_limits_patch(not_a_mapping)
    assert (seen.value.code, seen.value.status) == ("invalid_limits", 422)


@pytest.mark.parametrize(
    "key", ["unlimited", "max_sessions", "MAX_SESSION_SECONDS", "", "$set", 7, None]
)
def test_an_unknown_key_is_refused_even_next_to_a_valid_one(key: object) -> None:
    with pytest.raises(Invalid):
        check_limits_patch({"max_session_seconds": 60, key: 1})


@pytest.mark.parametrize("name", LIMIT_KEYS)
def test_a_value_one_past_either_end_is_refused(name: str) -> None:
    with pytest.raises(Invalid):
        check_limits_patch({name: getattr(CEILINGS, name) + 1})
    with pytest.raises(Invalid):
        check_limits_patch({name: getattr(FLOORS, name) - 1})


@pytest.mark.parametrize("name", LIMIT_KEYS)
@pytest.mark.parametrize(
    "junk", [None, True, False, 60.0, 60.5, "60", [60], {"v": 60}, float("inf")]
)
def test_a_value_that_is_not_a_whole_number_is_refused(name: str, junk: object) -> None:
    # Every key, not one: for a count, False and True are 0 and 1, which the range alone would let in.
    with pytest.raises(Invalid):
        check_limits_patch({name: junk})


def test_one_bad_entry_refuses_the_whole_patch() -> None:
    with pytest.raises(Invalid):
        check_limits_patch({"max_session_seconds": 60, "max_sessions_per_hour": -1})


def test_what_a_patch_allows_is_what_effective_limits_keeps() -> None:
    """The two functions describe one range: nothing the dashboard may write is changed on the way back."""
    for name in LIMIT_KEYS:
        for number in (getattr(FLOORS, name), getattr(CEILINGS, name)):
            patch = check_limits_patch({name: number})
            assert getattr(effective_limits(patch), name) == number


# --- the media type --------------------------------------------------------------------------------


def test_the_two_types_cover_exactly_the_extensions_storage_accepts() -> None:
    assert tuple(MEDIA_TYPES) == MEDIA_EXTENSIONS


@pytest.mark.parametrize(
    ("reported", "ext"),
    [
        ("video/webm", "webm"),
        ("video/webm;codecs=vp8,opus", "webm"),
        ("video/webm; codecs=vp9", "webm"),
        ("video/webm ;codecs=vp9", "webm"),
        ("VIDEO/WebM", "webm"),
        ("video/webm;", "webm"),
        ("video/mp4", "mp4"),
        ("video/mp4;codecs=avc1.42E01E,mp4a.40.2", "mp4"),
        ("Video/MP4", "mp4"),
    ],
)
def test_what_a_browser_recorder_reports_maps_to_one_extension(reported: str, ext: str) -> None:
    assert media_extension(reported) == ext


@pytest.mark.parametrize(
    "reported",
    [
        "",
        " ",
        ";",
        "video",
        "video/",
        "video/ogg",
        "video/webmx",
        "xvideo/webm",
        "video/webm/extra",
        "audio/webm",
        "application/octet-stream",
        "text/html",
        "image/svg+xml",
        "video/webm\n",
        "video/webm\r\nX: y",
        "video/webm\x00",
        "video/webm;codecs=\x00",
        "video/webm;\nfoo",
        "\nvideo/webm",
        "video/webm\u200b",  # a zero-width space after the name
        "vidéo/webm",
        "video/webm;codecs=vp8,é",  # a type we accept, with non-ASCII text after it
        "video/mp4;label=日本語",
        "video/webm;" + "x" * 200,  # over the length cap
        None,
        7,
        b"video/webm",
        ["video/webm"],
        {"type": "video/webm"},
    ],
)
def test_anything_else_is_not_a_recording(reported: object) -> None:
    assert media_extension(reported) is None


def test_the_length_cap_is_exact() -> None:
    at_cap = "video/webm;" + "x" * (200 - len("video/webm;"))
    assert len(at_cap) == 200
    assert media_extension(at_cap) == "webm"  # the control: right at the cap is still fine
    assert media_extension(at_cap + "x") is None


def test_the_signed_type_is_bare_and_fixed_per_extension() -> None:
    assert MEDIA_TYPES == {"webm": "video/webm", "mp4": "video/mp4"}
    for ext, signed in MEDIA_TYPES.items():
        assert ";" not in signed
        assert media_extension(signed) == ext  # the bare type reads back to its own extension
