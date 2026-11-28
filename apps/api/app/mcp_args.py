"""
Checking a tool call's arguments against the tool's input schema before anything runs, so a wrong argument is
answered with what is wrong and what is allowed, not with whatever the API makes of it (an id sent as the number
42 used to come back as `not_found`).

Only the part of JSON Schema the operations use: type, enum, minimum, maximum, minLength, maxLength, pattern,
items, maxItems and nullable (`anyOf` with null). Every sentence names the argument and its limits, never the
value that was sent.
"""

import re
from typing import Any

type Problem = tuple[str, Any]  # (a sentence naming the argument, what it may be)

_NAMES = {
    "string": "a string",
    "boolean": "true or false",
    "array": "a list",
    "object": "an object",
}
_TYPES: dict[str, type] = {"string": str, "boolean": bool, "array": list, "object": dict}


def _range(where: str, low: Any, high: Any) -> Problem:
    span = (
        f"from {low} to {high}"
        if low is not None and high is not None
        else f"at least {low}"
        if low is not None
        else f"at most {high}"
    )
    bounds = {k: v for k, v in (("min", low), ("max", high)) if v is not None}
    return f"`{where}` must be a whole number {span}.", bounds


def problem(value: Any, schema: dict[str, Any], where: str) -> Problem | None:
    """Why `value` is not acceptable for `schema`, or None when it is."""
    if "anyOf" in schema:  # `X | None`
        branches = schema["anyOf"]
        if any(problem(value, branch, where) is None for branch in branches):
            return None
        shown = next((b for b in branches if b.get("type") != "null"), branches[0])
        return problem(value, shown, where) or (f"`{where}` is not valid.", None)
    kind = schema.get("type")
    if kind == "null":
        return None if value is None else (f"`{where}` must be null.", None)
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            low, high = schema.get("minimum"), schema.get("maximum")
            return (
                _range(where, low, high)
                if low is not None or high is not None
                else (f"`{where}` must be a whole number.", None)
            )
        low, high = schema.get("minimum"), schema.get("maximum")
        if (low is not None and value < low) or (high is not None and value > high):
            return _range(where, low, high)
        return None
    if kind in _TYPES and not isinstance(value, _TYPES[kind]):
        return f"`{where}` must be {_NAMES[kind]}.", None
    if kind == "string":
        return _string(value, schema, where)
    if kind == "array":
        return _array(value, schema, where)
    if kind == "object":
        return _object(value, schema, where)
    return None


def _string(value: str, schema: dict[str, Any], where: str) -> Problem | None:
    if "enum" in schema and value not in schema["enum"]:
        allowed = list(schema["enum"])
        return f"`{where}` must be one of: {', '.join(map(str, allowed))}.", allowed
    longest, shortest = schema.get("maxLength"), schema.get("minLength")
    if longest is not None and len(value) > longest:
        return f"`{where}` must be at most {longest} characters.", {"maxLength": longest}
    if shortest is not None and len(value) < shortest:
        return f"`{where}` must be at least {shortest} characters.", {"minLength": shortest}
    pattern = schema.get("pattern")
    if pattern and re.search(pattern, value) is None:
        example = (schema.get("examples") or [None])[0]
        hint = f", like `{example}`" if example else ""
        return f"`{where}` is not in the expected form{hint}.", {"pattern": pattern}
    return None


def _array(value: list[Any], schema: dict[str, Any], where: str) -> Problem | None:
    most = schema.get("maxItems")
    if most is not None and len(value) > most:
        return f"`{where}` can hold at most {most} items.", {"maxItems": most}
    items = schema.get("items")
    if isinstance(items, dict):
        for index, item in enumerate(value):
            if found := problem(item, items, f"{where}[{index}]"):
                return found
    return None


def _object(value: dict[str, Any], schema: dict[str, Any], where: str) -> Problem | None:
    properties = schema.get("properties") or {}
    extra = schema.get("additionalProperties")
    for name, item in value.items():
        fits = properties.get(name, extra if isinstance(extra, dict) else None)
        if fits is not None and (found := problem(item, fits, f"{where}.{name}")):
            return found
    return None


def check_arguments(schema: dict[str, Any], args: dict[str, Any]) -> dict[str, Any] | None:
    """
    The error body for the first thing wrong with `args` (`{"error": {...}}`, as the API's own errors), or None.
    A null is an argument left out. Unknown arguments are refused, listing the ones that exist.
    """
    properties = schema.get("properties", {})
    for name in sorted(set(args) - set(properties)):
        return _error(
            f"`{name}` is not an argument of this tool. Its arguments are: "
            f"{', '.join(properties) or 'none'}.",
            name,
            list(properties),
        )
    for name in schema.get("required", []):
        if args.get(name) in (None, ""):
            return _error(f"`{name}` is required.", name, None)
    for name, value in args.items():
        if value is None:
            continue
        if found := problem(value, properties[name], name):
            return _error(found[0], name, found[1])
    return None


def _error(message: str, field: str, allowed: Any) -> dict[str, Any]:
    error: dict[str, Any] = {"code": "invalid", "message": message, "field": field}
    if allowed is not None:
        error["allowed"] = allowed
    return {"error": error}
