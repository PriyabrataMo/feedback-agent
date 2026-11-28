"""
`check_arguments`: a tool call's arguments against the tool's input schema, before anything runs. A wrong argument is
answered with which one and what is allowed, and never with the value that was sent.
"""

from typing import Any

import pytest

from app.mcp_args import check_arguments, problem

ID = {
    "type": "string",
    "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
    "examples": ["prj_0123456789abcdef"],
}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "project_id": ID,
        "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        "status": {"type": "string", "enum": ["active", "ended"]},
        "dry": {"type": "boolean"},
        "origins": {"type": "array", "items": {"type": "string", "maxLength": 20}, "maxItems": 2},
        "label": {"anyOf": [{"type": "string", "maxLength": 5}, {"type": "null"}]},
        "limits": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0}},
    },
    "required": ["project_id"],
    "additionalProperties": False,
}


def error_of(args: dict[str, Any]) -> dict[str, Any]:
    found = check_arguments(SCHEMA, args)
    assert found is not None, args
    assert set(found) == {"error"} and found["error"]["code"] == "invalid"
    return found["error"]


def test_arguments_that_fit_pass():
    good = {
        "project_id": "prj_1",
        "limit": 5,
        "status": "ended",
        "dry": False,
        "origins": ["a"],
        "label": None,
    }
    assert check_arguments(SCHEMA, good) is None
    assert (
        check_arguments(SCHEMA, {"project_id": "prj_1", "label": "five5", "limits": {"a": 0}})
        is None
    )


def test_a_missing_required_argument_is_named():
    for args in ({}, {"project_id": None}, {"project_id": ""}):
        error = error_of(args)
        assert error["field"] == "project_id" and error["message"] == "`project_id` is required."


def test_an_argument_that_does_not_exist_lists_those_that_do():
    error = error_of({"project_id": "x", "org_id": "org_1"})
    assert error["field"] == "org_id" and error["allowed"][0] == "project_id"
    assert (
        "org_1" not in error["message"]
    )  # the name is ours to say; it came from the client, but not the value


@pytest.mark.parametrize(
    ("args", "field", "said", "allowed"),
    [
        ({"project_id": 42}, "project_id", "must be a string", None),
        (
            {"project_id": "../x"},
            "project_id",
            "like `prj_0123456789abcdef`",
            {"pattern": ID["pattern"]},
        ),
        ({"project_id": "x", "limit": 0}, "limit", "from 1 to 200", {"min": 1, "max": 200}),
        ({"project_id": "x", "limit": 201}, "limit", "from 1 to 200", {"min": 1, "max": 200}),
        ({"project_id": "x", "limit": "5"}, "limit", "from 1 to 200", {"min": 1, "max": 200}),
        ({"project_id": "x", "limit": 1.5}, "limit", "whole number", {"min": 1, "max": 200}),
        ({"project_id": "x", "limit": True}, "limit", "whole number", {"min": 1, "max": 200}),
        (
            {"project_id": "x", "status": "bogus"},
            "status",
            "one of: active, ended",
            ["active", "ended"],
        ),
        ({"project_id": "x", "status": 1}, "status", "must be a string", None),
        ({"project_id": "x", "dry": "yes"}, "dry", "true or false", None),
        ({"project_id": "x", "dry": 1}, "dry", "true or false", None),
        ({"project_id": "x", "origins": "a"}, "origins", "must be a list", None),
        (
            {"project_id": "x", "origins": ["a", "b", "c"]},
            "origins",
            "at most 2 items",
            {"maxItems": 2},
        ),
        ({"project_id": "x", "origins": [1]}, "origins", "origins[0]` must be a string", None),
        (
            {"project_id": "x", "origins": ["x" * 21]},
            "origins",
            "at most 20 characters",
            {"maxLength": 20},
        ),
        (
            {"project_id": "x", "label": "toolong"},
            "label",
            "at most 5 characters",
            {"maxLength": 5},
        ),
        ({"project_id": "x", "label": 3}, "label", "string", None),
        ({"project_id": "x", "limits": []}, "limits", "must be an object", None),
        ({"project_id": "x", "limits": {"a": -1}}, "limits", "limits.a", {"min": 0}),
    ],
)
def test_each_kind_of_wrong_argument_says_what_is_wrong_and_what_is_allowed(
    args: dict[str, Any], field: str, said: str, allowed: Any
):
    error = error_of(args)
    assert error["field"] == field and said in error["message"], error
    assert error.get("allowed") == allowed
    for value in args.values():  # nothing that was sent comes back
        if isinstance(value, str) and len(value) > 2:
            assert value not in error["message"]


def test_a_null_means_left_out_for_optional_arguments_only():
    assert check_arguments(SCHEMA, {"project_id": "x", "limit": None, "status": None}) is None


def test_a_schema_the_checker_does_not_know_accepts_anything():
    assert problem("anything", {}, "x") is None
    assert problem([1, 2], {"type": "array"}, "x") is None
    assert problem({"a": 1}, {"type": "object"}, "x") is None
    assert problem(5, {"type": "number"}, "x") is None
