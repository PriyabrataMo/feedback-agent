"""
Structural validation for every filter, update and pipeline that reaches MongoDB through
app/db/scoped.py.

A MongoDB query is a tree of dicts, so each node is checked against an allow-list. That is exact
where scanning query text for dangerous words is not, and it needs no I/O, so the adversarial cases
are unit-tested without a database (tests/test_db_guards.py).
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from .errors import TenancyViolation

MAX_LIMIT: Final = 1000
MAX_CONTAINS_CHARS: Final = 100
_MAX_CONTAINS_FIELDS: Final = 8
_CONTROL_CHARS: Final = re.compile(r"[\x00-\x1f\x7f]")
_MAX_DEPTH: Final = 8
_MAX_NODES: Final = 2000
_MAX_PIPELINE_STAGES: Final = 20
# One request must not be able to ask the database to compare against an unbounded list.
_MAX_LIST_OPERAND: Final = 1000

_LOGICAL: Final = frozenset({"$and", "$or", "$nor"})
_VALUE_OPS: Final = frozenset(
    {
        "$eq",
        "$ne",
        "$gt",
        "$gte",
        "$lt",
        "$lte",
        "$in",
        "$nin",
        "$exists",
        "$size",
        "$all",
        "$elemMatch",
        "$not",
        "$type",
    }
)
UPDATE_OPS: Final = frozenset(
    {
        "$set",
        "$unset",
        "$inc",
        "$push",
        "$pull",
        "$addToSet",
        "$setOnInsert",
        "$currentDate",
        "$min",
        "$max",
        "$pop",
    }
)
PIPELINE_STAGES: Final = frozenset(
    {
        "$match",
        "$project",
        "$group",
        "$sort",
        "$limit",
        "$skip",
        "$count",
        "$unwind",
        "$addFields",
        "$set",
        "$unset",
        "$sortByCount",
    }
)
# Server-side JavaScript, cross-collection reads and writes, and server introspection. Nothing in
# this codebase needs them, and each one defeats the scope, so they are rejected wherever they appear.
FORBIDDEN_ANYWHERE: Final = frozenset(
    {
        "$where",
        "$function",
        "$accumulator",
        "$expr",
        "$lookup",
        "$graphLookup",
        "$unionWith",
        "$out",
        "$merge",
        "$currentOp",
        "$collStats",
        "$indexStats",
        "$listSessions",
        "$listLocalSessions",
        "$search",
        "$searchMeta",
        "$vectorSearch",
        "$documents",
        "$changeStream",
        "$jsonSchema",
        "$text",
    }
)


def _root(path: str) -> str:
    return path.split(".", 1)[0]


def _overlaps(path: str, secret: str) -> bool:
    """True if including `path` would return `secret` (equal, or one is a parent of the other)."""
    return path == secret or path.startswith(secret + ".") or secret.startswith(path + ".")


def _scan_forbidden(node: Any, depth: int = 0) -> None:
    """Reject any forbidden operator key anywhere in a nested value."""
    if depth > _MAX_DEPTH * 2:
        raise TenancyViolation("query is nested too deeply")
    if isinstance(node, Mapping):
        for key, value in node.items():
            if isinstance(key, str) and key in FORBIDDEN_ANYWHERE:
                raise TenancyViolation(f"operator {key} is not allowed")
            _scan_forbidden(value, depth + 1)
    elif isinstance(node, (list, tuple)):
        for item in node:
            _scan_forbidden(item, depth + 1)


def check_filter(
    filter_: Mapping[str, Any] | None,
    *,
    forbidden_fields: frozenset[str] = frozenset(),
    secret_fields: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """
    Validate a caller-supplied filter and return a plain-dict copy.

    `forbidden_fields` are the scope's own fields: callers never name them, the scope supplies
    them. Naming one (even with the right value) is rejected so a mistake is loud instead of a
    silently empty result.

    `secret_fields` can be matched only by an exact string. `{"token_hash": h}` is how a token is
    looked up; `{"token_hash": {"$gt": "a"}}` would let a query read the hash one comparison at a time.
    """
    if filter_ is None:
        return {}
    if not isinstance(filter_, Mapping):
        raise TenancyViolation(f"filter must be a mapping, got {type(filter_).__name__}")
    _walk_filter(filter_, forbidden_fields, secret_fields, 0, [0])
    return dict(filter_)


def _walk_filter(
    node: Mapping[str, Any],
    forbidden: frozenset[str],
    secret: frozenset[str],
    depth: int,
    budget: list[int],
) -> None:
    if depth > _MAX_DEPTH:
        raise TenancyViolation("filter is nested too deeply")
    for key, value in node.items():
        budget[0] += 1
        if budget[0] > _MAX_NODES:
            raise TenancyViolation("filter is too large")
        if not isinstance(key, str):
            raise TenancyViolation("filter keys must be strings")
        if key.startswith("$"):
            if key not in _LOGICAL:
                raise TenancyViolation(f"operator {key} is not allowed at the top of a filter")
            if not isinstance(value, (list, tuple)) or not value:
                raise TenancyViolation(f"{key} needs a non-empty list of filters")
            for sub in value:
                if not isinstance(sub, Mapping):
                    raise TenancyViolation(f"{key} entries must be filters")
                _walk_filter(sub, forbidden, secret, depth + 1, budget)
            continue
        if _root(key) in forbidden:
            raise TenancyViolation(
                f"filter names scope field {key!r}; the scope supplies it, do not pass it"
            )
        if any(_overlaps(key, name) for name in secret):
            # Only the secret's own path, matched by a non-empty string. A parent (`sink`) or a
            # child (`sink.secret_enc.x`) has no legitimate use and is easier to refuse than to reason about.
            if key not in secret or not isinstance(value, str) or not value:
                raise TenancyViolation(
                    f"{key!r} is secret: a filter may only match it by exact string"
                )
            continue
        _walk_condition(value, depth + 1, budget)


def _walk_condition(value: Any, depth: int, budget: list[int]) -> None:
    if depth > _MAX_DEPTH:
        raise TenancyViolation("filter is nested too deeply")
    if not isinstance(value, Mapping):
        _scan_forbidden(value)
        return
    dollar = [k for k in value if isinstance(k, str) and k.startswith("$")]
    if not dollar:
        _scan_forbidden(value)  # a literal sub-document compared for equality
        return
    if len(dollar) != len(value):
        raise TenancyViolation("a condition cannot mix operators and plain keys")
    for op, operand in value.items():
        if op not in _VALUE_OPS:
            raise TenancyViolation(f"operator {op} is not allowed in a filter")
        if op in ("$in", "$nin", "$all"):
            if not isinstance(operand, (list, tuple)):
                raise TenancyViolation(f"{op} needs a list")
            if len(operand) > _MAX_LIST_OPERAND:
                raise TenancyViolation(f"{op} takes at most {_MAX_LIST_OPERAND} values")
            if any(isinstance(item, Mapping) for item in operand):
                raise TenancyViolation(f"{op} takes plain values, not documents")
            _scan_forbidden(operand)
        elif op == "$elemMatch":
            if not isinstance(operand, Mapping):
                raise TenancyViolation("$elemMatch needs a document")
            if any(isinstance(k, str) and k.startswith("$") for k in operand):
                _walk_condition(operand, depth + 1, budget)
            else:
                _walk_filter(operand, frozenset(), frozenset(), depth + 1, budget)
        elif op == "$not":
            if not isinstance(operand, Mapping):
                raise TenancyViolation("$not needs an operator document")
            _walk_condition(operand, depth + 1, budget)
        else:
            _scan_forbidden(operand)


def contains_clause(
    text: str,
    fields: Sequence[str],
    *,
    forbidden_fields: frozenset[str] = frozenset(),
    secret_fields: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """
    "Contains `text`, ignoring case" on any of `fields`: a list's search box. This is the only way a caller's
    text becomes a regular expression, and it is escaped here, so it can only ever match itself: no pattern
    to abuse, no backtracking. `$regex` itself stays refused in `check_filter`.
    """
    if not 1 <= len(text) <= MAX_CONTAINS_CHARS or _CONTROL_CHARS.search(text):
        raise TenancyViolation(
            f"search text must be 1 to {MAX_CONTAINS_CHARS} characters with no control characters"
        )
    if not fields or len(fields) > _MAX_CONTAINS_FIELDS:
        raise TenancyViolation(f"search needs between 1 and {_MAX_CONTAINS_FIELDS} fields")
    for field in fields:
        if (
            not field
            or field.startswith("$")
            or _root(field) in forbidden_fields
            or any(_overlaps(field, name) for name in secret_fields)
        ):
            raise TenancyViolation(f"cannot search {field!r}")
    pattern = re.escape(text)
    return {"$or": [{field: {"$regex": pattern, "$options": "i"}} for field in fields]}


def check_update(
    update: Mapping[str, Any] | Sequence[Any],
    *,
    protected: frozenset[str],
    immutable: frozenset[str],
    upsert: bool,
) -> dict[str, Any]:
    """
    Validate an update document. `protected` fields (`_id` and the tenant fields) may never be
    written. `immutable` fields may only be written by `$setOnInsert` on an upsert.
    Aggregation-pipeline updates and `$rename` are rejected: both can write any field.
    """
    if not isinstance(update, Mapping):
        raise TenancyViolation(
            "update must be an operator document; pipeline updates are not allowed"
        )
    if not update:
        raise TenancyViolation("update is empty")
    for op, body in update.items():
        if op not in UPDATE_OPS:
            raise TenancyViolation(f"update operator {op!r} is not allowed")
        if not isinstance(body, Mapping) or not body:
            raise TenancyViolation(f"{op} needs a non-empty document")
        for path in body:
            if not isinstance(path, str) or not path or path.startswith("$"):
                raise TenancyViolation(f"{op} has an invalid field path {path!r}")
            root = _root(path)
            if root in protected:
                raise TenancyViolation(f"update may not touch {root!r}")
            if root in immutable and not (op == "$setOnInsert" and upsert):
                raise TenancyViolation(f"field {root!r} is immutable after insert")
        _scan_forbidden(body)
    return dict(update)


def check_insert(document: Mapping[str, Any], *, scope_fields: frozenset[str]) -> dict[str, Any]:
    """
    Validate a document about to be inserted. It must carry a string `_id` and must not name the
    scope's fields (the scope supplies them). Free-form values (end-user data) are not scanned:
    they are data, never used to build queries, and rejecting them would let a visitor trigger errors.
    """
    if not isinstance(document, Mapping):
        raise TenancyViolation("document must be a mapping")
    if not isinstance(document.get("_id"), str) or not document["_id"]:
        raise TenancyViolation("documents need a string _id generated by app/tenancy/ids.py")
    for key in document:
        if not isinstance(key, str) or key.startswith("$") or "." in key:
            raise TenancyViolation(f"invalid top-level field name {key!r}")
        if key in scope_fields:
            raise TenancyViolation(f"document names scope field {key!r}; the scope supplies it")
    return dict(document)


def check_pipeline(
    pipeline: Sequence[Mapping[str, Any]],
    *,
    forbidden_fields: frozenset[str],
    secret_fields: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Validate an aggregation pipeline against the stage allow-list; `$match` is held to filter rules."""
    if not isinstance(pipeline, (list, tuple)) or not pipeline:
        raise TenancyViolation("pipeline must be a non-empty list of stages")
    if len(pipeline) > _MAX_PIPELINE_STAGES:
        raise TenancyViolation("pipeline has too many stages")
    checked: list[dict[str, Any]] = []
    for stage in pipeline:
        if not isinstance(stage, Mapping) or len(stage) != 1:
            raise TenancyViolation("each pipeline stage must be a single-key document")
        ((name, body),) = stage.items()
        if name not in PIPELINE_STAGES:
            raise TenancyViolation(f"pipeline stage {name!r} is not allowed")
        if name == "$match":
            check_filter(body, forbidden_fields=forbidden_fields, secret_fields=secret_fields)
        elif name == "$limit":
            check_limit(body)
        else:
            _scan_forbidden(body)
        checked.append(dict(stage))
    return checked


def check_limit(limit: object) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise TenancyViolation(f"limit must be an integer between 1 and {MAX_LIMIT}")
    return limit


def check_sort(
    sort: Sequence[tuple[str, int]] | None, *, secret_fields: frozenset[str] = frozenset()
) -> list[tuple[str, int]] | None:
    if sort is None:
        return None
    out: list[tuple[str, int]] = []
    for item in sort:
        if (
            not isinstance(item, (tuple, list))
            or len(item) != 2
            or not isinstance(item[0], str)
            or item[0].startswith("$")
            or isinstance(item[1], bool)  # True == 1, but a direction is a number
            or item[1] not in (1, -1)
        ):
            raise TenancyViolation("sort must be a list of (field, 1 | -1) pairs")
        if any(_overlaps(item[0], name) for name in secret_fields):
            raise TenancyViolation(f"cannot sort on secret field {item[0]!r}")
        out.append((item[0], item[1]))
    return out


def check_projection(projection: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Projections may only include or exclude fields; computed projections can run expressions."""
    if projection is None:
        return None
    if not isinstance(projection, Mapping):
        raise TenancyViolation("projection must be a mapping")
    for key, value in projection.items():
        if not isinstance(key, str) or key.startswith("$"):
            raise TenancyViolation(f"invalid projection field {key!r}")
        if not isinstance(value, (bool, int)) or value not in (0, 1):
            raise TenancyViolation("projection values must be 0 or 1")
    return dict(projection)


def build_projection(
    projection: Mapping[str, Any] | None,
    *,
    secret_fields: frozenset[str],
    reveal: Sequence[str] = (),
) -> dict[str, Any] | None:
    """
    Validate a projection and hide the collection's secret fields from it unless `reveal` names them.

    No projection  -> exclude the hidden secrets.
    Exclusion      -> add the hidden secrets to the exclusions.
    Inclusion      -> refuse if it would include a hidden secret (naming a parent like `sink`
                      would include `sink.secret_enc`, so that is refused too).
    """
    unknown = set(reveal) - secret_fields
    if unknown:
        raise TenancyViolation(f"reveal names fields that are not secret: {sorted(unknown)}")
    hidden = secret_fields - set(reveal)
    checked = check_projection(projection)
    if checked is None:
        return {name: 0 for name in sorted(hidden)} or None
    included = [k for k, v in checked.items() if k != "_id" and v]
    if included:
        for key in included:
            if any(_overlaps(key, secret) for secret in hidden):
                raise TenancyViolation(f"projection would include a secret field via {key!r}")
        return checked
    if checked.get("_id") and set(checked) == {"_id"}:
        return checked  # `{"_id": 1}` includes nothing else; appending exclusions would be invalid
    # An exclusion projection. `_id: 1` is redundant in it (and may not be mixed with exclusions).
    kept = {k: v for k, v in checked.items() if not (k == "_id" and v)}
    # PyMongo turns an empty projection into `{"_id": 1}`, which would be a surprising result here.
    return {**kept, **{name: 0 for name in sorted(hidden)}} or None


def check_keyed(filter_: Mapping[str, Any], keys: Sequence[str]) -> None:
    """
    Identity collections are reached only by keyed lookup: the filter must equal-match one of the
    lookup keys with a plain string, so there is no way to scan or enumerate them.
    """
    if not any(isinstance(filter_.get(key), str) and filter_.get(key) for key in keys):
        raise TenancyViolation(f"filter must look up by one of {list(keys)} with a string value")


def check_keyed_all(filter_: Mapping[str, Any], keys: Sequence[str]) -> None:
    """A system door that must be addressed by every one of `keys`, each an exact non-empty string."""
    missing = [k for k in keys if not (isinstance(filter_.get(k), str) and filter_.get(k))]
    if missing:
        raise TenancyViolation(f"filter must match {missing} with a string value")


def check_upsert_filter(filter_: Mapping[str, Any]) -> None:
    """Upserts must name the new document's `_id` so ids are always our string ids, never ObjectIds."""
    if not isinstance(filter_.get("_id"), str) or not filter_["_id"]:
        raise TenancyViolation("upsert needs a string _id equality in the filter")
