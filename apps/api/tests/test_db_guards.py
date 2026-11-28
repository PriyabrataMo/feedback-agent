"""
app/db/guards.py needs no database: every rule is a check on a dict, so the adversarial cases are
exact and fast. Each group pairs what must be refused with what must still pass, so a guard that
refuses everything cannot satisfy these tests. The Hypothesis properties at the end say what has to
hold for *any* input, judged by small oracles that do not share code with the guards.
"""

import re
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from app.db import TenancyViolation, guards
from app.db.guards import FORBIDDEN_ANYWHERE, MAX_LIMIT, UPDATE_OPS

SCOPE = frozenset({"org_id", "project_id"})
SECRET = frozenset({"token_hash", "sink.secret_enc"})


def bad(filter_: Any, match: str, **kw: Any) -> None:
    with pytest.raises(TenancyViolation, match=match):
        guards.check_filter(filter_, **kw)


# --- filters ------------------------------------------------------------------------------------

ACCEPTED_FILTERS = [
    {},
    {"a": 1},
    {"a": None},
    {"a.b": "x"},
    {"a": {"$gt": 1, "$lt": 5}},
    {"a": {"$in": [1, 2, 3]}},
    {"a": {"$nin": []}},
    {"a": {"$exists": True}},
    {"a": {"$ne": None}},
    {"a": {"$size": 2}},
    {"a": {"$type": "string"}},
    {"a": {"$all": ["x", "y"]}},
    {"a": {"$not": {"$gt": 1}}},
    {"a": {"$elemMatch": {"x": 1, "y": {"$gt": 2}}}},
    {"a": {"$elemMatch": {"$gt": 1, "$lt": 4}}},
    {"$or": [{"a": 1}, {"b": {"$in": [1, 2]}}]},
    {"$and": [{"a": 1}, {"$or": [{"b": 1}, {"c": 2}]}]},
    {"$nor": [{"a": 1}]},
    {"a": {"b": {"c": 1}}},  # a literal sub-document compared for equality
    {"_id": "ses_1", "status": {"$in": ["active", "ended"]}},
    # inside $elemMatch the fields belong to the array element, not to the scoped document
    {"items": {"$elemMatch": {"org_id": 1}}},
]


@pytest.mark.parametrize("filter_", ACCEPTED_FILTERS, ids=repr)
def test_ordinary_filters_pass_and_come_back_unchanged(filter_: dict[str, Any]) -> None:
    assert guards.check_filter(filter_, forbidden_fields=SCOPE, secret_fields=SECRET) == filter_


def test_none_is_the_empty_filter_and_the_result_is_a_copy() -> None:
    assert guards.check_filter(None) == {}
    original = {"a": 1}
    checked = guards.check_filter(original)
    checked["b"] = 2
    assert original == {"a": 1}


REJECTED_FILTERS = {
    "top-level $where": ({"$where": "this.a == 1"}, "not allowed at the top"),
    "top-level $expr": ({"$expr": {"$eq": ["$a", 1]}}, "not allowed at the top"),
    "top-level $text": ({"$text": {"$search": "x"}}, "not allowed at the top"),
    "top-level $jsonSchema": ({"$jsonSchema": {}}, "not allowed at the top"),
    "top-level unknown operator": ({"$bogus": [{"a": 1}]}, "not allowed at the top"),
    "$where as a field operator": ({"a": {"$where": "1"}}, "operator \\$where is not allowed"),
    "$expr as a field operator": ({"a": {"$expr": {"$eq": [1, 1]}}}, "operator \\$expr is not"),
    "$regex is not on the list": ({"a": {"$regex": ".*"}}, "operator \\$regex is not allowed"),
    "$mod is not on the list": ({"a": {"$mod": [2, 0]}}, "operator \\$mod is not allowed"),
    "$function inside $eq": ({"a": {"$eq": {"$function": {}}}}, "operator \\$function"),
    "$where inside a literal sub-document": ({"a": {"b": {"$where": "x"}}}, "operator \\$where"),
    "$where inside a list of values": ({"a": [{"$where": "x"}]}, "operator \\$where"),
    "$where hidden in a nested $in list": ({"a": {"$in": [[{"$where": "x"}]]}}, "operator"),
    "$where hidden in a nested $all list": ({"a": {"$all": [[{"$where": "x"}]]}}, "operator"),
    "$where inside $not": ({"a": {"$not": {"$where": "x"}}}, "operator \\$where is not allowed"),
    "operators mixed with plain keys": ({"a": {"$gt": 1, "b": 2}}, "cannot mix operators"),
    "$in holding a document": ({"a": {"$in": [{"$gt": 1}]}}, "plain values, not documents"),
    "$in that is not a list": ({"a": {"$in": "abc"}}, "needs a list"),
    "$nin that is a document": ({"a": {"$nin": {"$gt": 1}}}, "needs a list"),
    "$in with an unbounded list": ({"a": {"$in": list(range(1001))}}, "at most 1000 values"),
    "empty $or": ({"$or": []}, "non-empty list"),
    "$or that is not a list": ({"$or": {"a": 1}}, "non-empty list"),
    "$or holding a non-filter": ({"$or": [1]}, "entries must be filters"),
    "$elemMatch that is not a document": ({"a": {"$elemMatch": "x"}}, "needs a document"),
    "$not that is not a document": ({"a": {"$not": "x"}}, "operator document"),
    "a non-string key": ({1: "x"}, "keys must be strings"),
}


@pytest.mark.parametrize(
    ("filter_", "match"), REJECTED_FILTERS.values(), ids=list(REJECTED_FILTERS)
)
def test_dangerous_filters_are_refused_for_the_right_reason(
    filter_: dict[Any, Any], match: str
) -> None:
    bad(filter_, match, forbidden_fields=SCOPE, secret_fields=SECRET)


@pytest.mark.parametrize("not_a_mapping", ["a", 5, [("a", 1)], ("a", 1)])
def test_a_filter_must_be_a_mapping(not_a_mapping: Any) -> None:
    bad(not_a_mapping, "must be a mapping")


def test_filters_have_a_depth_and_a_size_limit() -> None:
    nested_or: dict[str, Any] = {"a": 1}
    for _ in range(9):
        nested_or = {"$or": [nested_or]}
    bad(nested_or, "nested too deeply")

    nested_elem: dict[str, Any] = {"x": 1}
    for _ in range(6):
        nested_elem = {"a": {"$elemMatch": nested_elem}}
    bad(nested_elem, "nested too deeply")

    deep_value: Any = 1
    for _ in range(20):
        deep_value = [deep_value]
    bad({"a": deep_value}, "nested too deeply")

    bad({"$or": [{"a": 1} for _ in range(2500)]}, "too large")

    # controls: the same shapes, within the limits
    shallow_or: dict[str, Any] = {"a": 1}
    for _ in range(4):
        shallow_or = {"$or": [shallow_or]}
    assert guards.check_filter(shallow_or) == shallow_or
    assert guards.check_filter({"$or": [{"a": 1} for _ in range(100)]})


# --- scope fields -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filter_",
    [
        {"org_id": "org_a"},  # even with the right value: the scope supplies it
        {"org_id": {"$ne": "org_a"}},
        {"org_id.x": 1},
        {"project_id": "p"},
        {"$or": [{"org_id": "org_b"}, {"a": 1}]},
        {"$and": [{"a": 1}, {"$or": [{"project_id": "p"}]}]},
        {"$nor": [{"org_id": "org_b"}]},
    ],
    ids=repr,
)
def test_a_filter_may_not_name_a_scope_field(filter_: dict[str, Any]) -> None:
    bad(filter_, "scope field", forbidden_fields=SCOPE)


def test_a_field_that_merely_starts_like_a_scope_field_is_fine() -> None:
    for name in ("org_identity", "xorg_id", "project", "org"):
        assert guards.check_filter({name: 1}, forbidden_fields=SCOPE) == {name: 1}


# --- secret fields: exact string only -----------------------------------------------------------

SECRET_EXACT_OK = [
    {"token_hash": "a" * 64},
    {"sink.secret_enc": "v1:abc"},
    {"$or": [{"token_hash": "a"}, {"token_hash": "b"}]},
    {"sink.kind": "webhook"},  # a neighbour of a secret is not a secret
    {"sink.options.url": {"$gt": "a"}},
    {"token_hashes": {"$gt": "a"}},  # a different field that shares a prefix
]

SECRET_RANGE_REFUSED = [
    {"token_hash": {"$gt": "a"}},
    {"token_hash": {"$gte": ""}},
    {"token_hash": {"$ne": "x"}},
    {"token_hash": {"$in": ["a", "b"]}},
    {"token_hash": {"$nin": ["a"]}},
    {"token_hash": {"$exists": True}},
    {"token_hash": {"$not": {"$eq": "a"}}},
    {"token_hash": {"$type": "string"}},
    {"token_hash": None},
    {"token_hash": ""},
    {"token_hash": 5},
    {"token_hash": ["a"]},
    {"token_hash": {"x": "y"}},
    {"token_hash.x": "y"},  # a child path overlaps the secret too
    {"sink": {"kind": "webhook"}},  # a parent path would match against the secret inside it
    {"sink": {"$exists": True}},
    {"sink.secret_enc": {"$gt": "v1"}},
    {"sink.secret_enc.x": "y"},
    {"$or": [{"token_hash": {"$gt": "a"}}]},
    {"$and": [{"a": 1}, {"$nor": [{"sink.secret_enc": {"$lt": "z"}}]}]},
]


@pytest.mark.parametrize("filter_", SECRET_EXACT_OK, ids=repr)
def test_a_secret_field_can_be_matched_by_exact_string(filter_: dict[str, Any]) -> None:
    assert guards.check_filter(filter_, secret_fields=SECRET) == filter_


@pytest.mark.parametrize("filter_", SECRET_RANGE_REFUSED, ids=repr)
def test_a_secret_field_cannot_be_probed_with_a_range_or_pattern(filter_: dict[str, Any]) -> None:
    bad(filter_, "is secret", secret_fields=SECRET)


@pytest.mark.parametrize("filter_", SECRET_RANGE_REFUSED, ids=repr)
def test_the_same_filters_pass_when_the_field_is_not_secret(filter_: dict[str, Any]) -> None:
    # control for the group above: it is the secrecy that refuses them, not their shape
    assert guards.check_filter(filter_) == filter_
    assert guards.check_filter(filter_, forbidden_fields=SCOPE) == filter_


# --- limits, sorts, projections -----------------------------------------------------------------


@pytest.mark.parametrize("limit", [1, 2, 500, MAX_LIMIT])
def test_limit_accepts_the_allowed_range(limit: int) -> None:
    assert guards.check_limit(limit) == limit


@pytest.mark.parametrize("limit", [0, -1, MAX_LIMIT + 1, True, False, "5", None, 1.5, [1]])
def test_limit_refuses_everything_else(limit: Any) -> None:
    with pytest.raises(TenancyViolation, match="limit must be"):
        guards.check_limit(limit)


def test_sort_accepts_plain_field_directions() -> None:
    assert guards.check_sort(None) is None
    assert guards.check_sort([]) == []
    assert guards.check_sort([("a", 1), ("b.c", -1)]) == [("a", 1), ("b.c", -1)]
    assert guards.check_sort([["a", 1]]) == [("a", 1)]
    assert guards.check_sort([("sink.kind", 1)], secret_fields=SECRET) == [("sink.kind", 1)]


@pytest.mark.parametrize(
    "sort",
    [
        [("a", 2)],
        [("a", 0)],
        [("a", True)],
        [("a", "asc")],
        [("$natural", 1)],
        [("a",)],
        [("a", 1, 1)],
        [1],
        ["a"],
        [(5, 1)],
    ],
    ids=repr,
)
def test_sort_refuses_anything_that_is_not_a_field_and_a_direction(sort: Any) -> None:
    with pytest.raises(TenancyViolation, match="sort must be"):
        guards.check_sort(sort)


@pytest.mark.parametrize(
    "field", ["token_hash", "token_hash.x", "sink", "sink.secret_enc", "sink.secret_enc.x"]
)
def test_sort_refuses_a_secret_field_and_its_parents_and_children(field: str) -> None:
    with pytest.raises(TenancyViolation, match="secret field"):
        guards.check_sort([(field, 1)], secret_fields=SECRET)


def test_a_secret_can_be_revealed_but_never_for_a_field_that_is_not_secret() -> None:
    assert guards.build_projection(None, secret_fields=SECRET, reveal=["token_hash"]) == {
        "sink.secret_enc": 0
    }
    with pytest.raises(TenancyViolation, match="not secret"):
        guards.build_projection(None, secret_fields=SECRET, reveal=["status"])


PROJECTIONS = {
    # name: (projection, secrets, reveal, expected)
    "no projection hides the secrets": (None, SECRET, (), {"sink.secret_enc": 0, "token_hash": 0}),
    "no projection and no secrets": (None, frozenset(), (), None),
    "an empty projection and no secrets": ({}, frozenset(), (), None),
    "an empty projection hides the secrets": (
        {},
        SECRET,
        (),
        {"sink.secret_enc": 0, "token_hash": 0},
    ),
    "an inclusion that avoids them": (
        {"a": 1, "sink.kind": 1},
        SECRET,
        (),
        {"a": 1, "sink.kind": 1},
    ),
    "an exclusion gains them": (
        {"a": 0},
        SECRET,
        (),
        {"a": 0, "sink.secret_enc": 0, "token_hash": 0},
    ),
    "a revealed secret may be included": (
        {"token_hash": 1},
        SECRET,
        ["token_hash"],
        {"token_hash": 1},
    ),
    "only _id": ({"_id": 1}, SECRET, (), {"_id": 1}),
    "without _id": ({"_id": 0}, SECRET, (), {"_id": 0, "sink.secret_enc": 0, "token_hash": 0}),
    "_id beside an exclusion": (
        {"_id": 1, "a": 0},
        SECRET,
        (),
        {"a": 0, "sink.secret_enc": 0, "token_hash": 0},
    ),
    "booleans are directions too": ({"a": True}, SECRET, (), {"a": True}),
}


@pytest.mark.parametrize(
    ("projection", "secrets", "reveal", "expected"), PROJECTIONS.values(), ids=list(PROJECTIONS)
)
def test_build_projection(
    projection: Any, secrets: frozenset[str], reveal: Any, expected: Any
) -> None:
    assert guards.build_projection(projection, secret_fields=secrets, reveal=reveal) == expected


@pytest.mark.parametrize(
    ("projection", "match"),
    [
        ({"token_hash": 1}, "would include a secret"),
        ({"sink": 1}, "would include a secret"),  # the parent includes its secret child
        ({"sink.secret_enc": 1, "a": 1}, "would include a secret"),
        ({"a": "$token_hash"}, "must be 0 or 1"),  # a computed value could copy a secret
        ({"a": {"$literal": 1}}, "must be 0 or 1"),
        ({"a": 2}, "must be 0 or 1"),
        ({"$x": 1}, "invalid projection field"),
        ({"": 1}, None),
    ],
    ids=repr,
)
def test_a_projection_cannot_reach_a_secret_or_compute_a_value(
    projection: Any, match: str | None
) -> None:
    if match is None:  # the empty field name is not an error here; the server decides
        guards.build_projection(projection, secret_fields=SECRET)
        return
    with pytest.raises(TenancyViolation, match=match):
        guards.build_projection(projection, secret_fields=SECRET)


# --- updates ------------------------------------------------------------------------------------

PROTECTED = frozenset({"_id", "org_id", "project_id"})
IMMUTABLE = frozenset({"created_at", "prefix"})


def update(doc: Any, *, upsert: bool = False) -> dict[str, Any]:
    return guards.check_update(doc, protected=PROTECTED, immutable=IMMUTABLE, upsert=upsert)


@pytest.mark.parametrize(
    "doc",
    [
        {"$set": {"status": "ended", "a.b": 1}},
        {"$inc": {"n": 1}},
        {"$push": {"transcript": {"$each": [1, 2]}}},
        {"$unset": {"x": ""}},
        {"$set": {"a.$[].b": 1}},
        {"$currentDate": {"updated_at": True}},
        {"$set": {"status": "x"}, "$inc": {"n": 1}},
    ],
    ids=repr,
)
def test_ordinary_updates_pass(doc: dict[str, Any]) -> None:
    assert update(doc) == doc


UPDATE_REJECTS = {
    "a pipeline update": ([{"$set": {"a": 1}}], "pipeline updates are not allowed"),
    "an empty update": ({}, "update is empty"),
    "an empty operator body": ({"$set": {}}, "non-empty document"),
    "a body that is not a document": ({"$set": 5}, "non-empty document"),
    "$rename can write any field": ({"$rename": {"a": "org_id"}}, "not allowed"),
    "a replacement document": ({"a": 1}, "not allowed"),
    "an unknown operator": ({"$bogus": {"a": 1}}, "not allowed"),
    "an operator as a field path": ({"$set": {"$where": 1}}, "invalid field path"),
    "an empty field path": ({"$set": {"": 1}}, "invalid field path"),
    "a non-string field path": ({"$set": {5: 1}}, "invalid field path"),
    "setting org_id": ({"$set": {"org_id": "org_b"}}, "may not touch"),
    "a path below org_id": ({"$set": {"org_id.x": 1}}, "may not touch"),
    "unsetting project_id": ({"$unset": {"project_id": ""}}, "may not touch"),
    "incrementing _id": ({"$inc": {"_id": 1}}, "may not touch"),
    "setting an immutable field": ({"$set": {"created_at": 1}}, "immutable"),
    "pushing to an immutable field": ({"$push": {"prefix": "x"}}, "immutable"),
    "$setOnInsert without an upsert": ({"$setOnInsert": {"created_at": 1}}, "immutable"),
    "a forbidden operator in a value": ({"$set": {"a": {"$function": {}}}}, "operator"),
}


@pytest.mark.parametrize(("doc", "match"), UPDATE_REJECTS.values(), ids=list(UPDATE_REJECTS))
def test_dangerous_updates_are_refused_for_the_right_reason(doc: Any, match: str) -> None:
    with pytest.raises(TenancyViolation, match=match):
        update(doc)


def test_an_immutable_field_can_be_written_once_by_set_on_insert_during_an_upsert() -> None:
    doc = {"$setOnInsert": {"created_at": 1, "prefix": "x"}, "$set": {"status": "a"}}
    assert update(doc, upsert=True) == doc
    # the same immutable field through $set is refused even during an upsert
    with pytest.raises(TenancyViolation, match="immutable"):
        update({"$set": {"created_at": 1}}, upsert=True)
    # and the tenant fields are refused even through $setOnInsert
    with pytest.raises(TenancyViolation, match="may not touch"):
        update({"$setOnInsert": {"org_id": "org_b"}}, upsert=True)


# --- inserts, pipelines, keyed lookups ----------------------------------------------------------


def test_insert_needs_a_string_id_and_may_not_name_scope_fields_or_operators() -> None:
    ok = {"_id": "x", "a": 1, "nested": {"$weird": 1, "dot.ted": 2}, "list": [{"$where": "x"}]}
    assert guards.check_insert(ok, scope_fields=SCOPE) == ok  # end-user data is data, not a query
    for doc, match in [
        ({"a": 1}, "string _id"),
        ({"_id": 5}, "string _id"),
        ({"_id": ""}, "string _id"),
        ({"_id": "x", "org_id": "org_b"}, "scope field"),
        ({"_id": "x", "project_id": "p"}, "scope field"),
        ({"_id": "x", "$set": 1}, "invalid top-level"),
        ({"_id": "x", "a.b": 1}, "invalid top-level"),
        ({"_id": "x", 5: 1}, "invalid top-level"),
    ]:
        with pytest.raises(TenancyViolation, match=match):
            guards.check_insert(doc, scope_fields=SCOPE)
    with pytest.raises(TenancyViolation, match="must be a mapping"):
        guards.check_insert([("_id", "x")], scope_fields=SCOPE)  # type: ignore[arg-type]


def pipeline(*stages: dict[str, Any], **kw: Any) -> list[dict[str, Any]]:
    return guards.check_pipeline(list(stages), forbidden_fields=SCOPE, **kw)


def test_a_pipeline_is_held_to_a_stage_allow_list() -> None:
    ok = [
        {"$match": {"status": "ended"}},
        {"$group": {"_id": "$status", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
        {"$limit": 10},
        {"$project": {"_id": 0, "n": 1}},
    ]
    assert pipeline(*ok) == ok
    for stage in (
        {"$lookup": {"from": "orgs", "localField": "org_id", "foreignField": "_id", "as": "o"}},
        {"$graphLookup": {"from": "orgs"}},
        {"$unionWith": "orgs"},
        {"$out": "stolen"},
        {"$merge": {"into": "stolen"}},
        {"$collStats": {}},
        {"$indexStats": {}},
        {"$currentOp": {}},
        {"$search": {}},
        {"$replaceRoot": {"newRoot": "$a"}},
        {"$facet": {"a": []}},
        {"$bucket": {}},
    ):
        with pytest.raises(TenancyViolation, match="not allowed"):
            pipeline(stage)


def test_a_pipeline_cannot_smuggle_an_operator_into_a_stage_body() -> None:
    for stage in (
        {"$addFields": {"x": {"$function": {"body": "x", "args": [], "lang": "js"}}}},
        {"$group": {"_id": None, "x": {"$accumulator": {}}}},
        {"$project": {"x": {"$expr": 1}}},
        {"$match": {"$expr": {"$eq": [1, 1]}}},
        {"$match": {"x": {"$where": "1"}}},
        {"$match": {"org_id": "org_b"}},  # the scope's own field
        {"$match": {"$or": [{"project_id": "p"}]}},
    ):
        with pytest.raises(TenancyViolation):
            pipeline(stage)


def test_a_pipeline_is_bounded_and_well_formed() -> None:
    for stages, match in [
        ([], "non-empty list"),
        ("nope", "non-empty list"),
        ([{"$match": {}, "$limit": 1}], "single-key"),
        ([{}], "single-key"),
        ([5], "single-key"),
        ([{"$limit": 0}], "limit must be"),
        ([{"$limit": MAX_LIMIT + 1}], "limit must be"),
        ([{"$match": {}}] * 21, "too many stages"),
    ]:
        with pytest.raises(TenancyViolation, match=match):
            guards.check_pipeline(stages, forbidden_fields=SCOPE)  # type: ignore[arg-type]
    assert len(pipeline(*([{"$match": {}}] * 20))) == 20


def test_a_pipeline_match_may_not_probe_a_secret() -> None:
    with pytest.raises(TenancyViolation, match="is secret"):
        pipeline({"$match": {"token_hash": {"$gt": "a"}}}, secret_fields=SECRET)
    assert pipeline({"$match": {"token_hash": "abc"}}, secret_fields=SECRET)


def test_keyed_lookup_accepts_any_one_of_the_keys() -> None:
    for ok in ({"_id": "a"}, {"email_lc": "a@b.c"}, {"_id": "a", "status": "x"}):
        guards.check_keyed(ok, ("_id", "email_lc"))
    for refused in (
        {},
        {"status": "x"},
        {"_id": ""},
        {"_id": 5},
        {"_id": None},
        {"_id": {"$ne": None}},
        {"_id": {"$in": ["a"]}},
        {"$or": [{"_id": "a"}]},
    ):
        with pytest.raises(TenancyViolation, match="look up by"):
            guards.check_keyed(refused, ("_id", "email_lc"))


def test_keyed_all_needs_every_key() -> None:
    guards.check_keyed_all({"org_id": "o", "user_id": "u", "x": 1}, ("org_id", "user_id"))
    guards.check_keyed_all({"x": {"$gt": 1}}, ())  # no required keys: nothing to check
    for refused in (
        {},
        {"org_id": "o"},
        {"user_id": "u"},
        {"org_id": "o", "user_id": ""},
        {"org_id": "o", "user_id": {"$ne": None}},
        {"$or": [{"org_id": "o", "user_id": "u"}]},
    ):
        with pytest.raises(TenancyViolation, match="must match"):
            guards.check_keyed_all(refused, ("org_id", "user_id"))


def test_an_upsert_must_name_a_string_id() -> None:
    guards.check_upsert_filter({"_id": "x", "a": 1})
    for refused in ({}, {"a": 1}, {"_id": 5}, {"_id": ""}, {"_id": {"$ne": None}}):
        with pytest.raises(TenancyViolation, match="string _id"):
            guards.check_upsert_filter(refused)


# --- search text --------------------------------------------------------------------------------


def test_search_text_becomes_an_escaped_case_insensitive_match_on_each_field() -> None:
    clause = guards.contains_clause("a.c (1)+", ["url", "end_user.userId"])
    assert clause == {
        "$or": [
            {field: {"$regex": r"a\.c\ \(1\)\+", "$options": "i"}}
            for field in ("url", "end_user.userId")
        ]
    }


@pytest.mark.parametrize(
    "text", ["", "x" * (guards.MAX_CONTAINS_CHARS + 1), "a\x00b", "a\nb", "\x7f"]
)
def test_search_text_is_short_and_free_of_control_characters(text: str) -> None:
    with pytest.raises(TenancyViolation, match="search text"):
        guards.contains_clause(text, ["a"])


def test_the_longest_search_text_and_a_unicode_one_pass() -> None:
    guards.contains_clause("x" * guards.MAX_CONTAINS_CHARS, ["a"])
    assert guards.contains_clause("日本語 ü", ["a"])["$or"][0]["a"]["$options"] == "i"


@pytest.mark.parametrize(
    ("fields", "match"),
    [
        ([], "between 1 and"),
        (["a"] * 9, "between 1 and"),
        ([""], "cannot search"),
        (["$where"], "cannot search"),
        (["org_id"], "cannot search"),  # the scope's own field
        (["project_id.x"], "cannot search"),
        (
            ["token_hash"],
            "cannot search",
        ),  # a secret is matched by exact string only, never searched
        (["sink"], "cannot search"),  # a parent of a secret
        (["sink.secret_enc.x"], "cannot search"),
    ],
)
def test_search_names_between_one_and_eight_plain_fields(fields: list[str], match: str) -> None:
    with pytest.raises(TenancyViolation, match=match):
        guards.contains_clause("x", fields, forbidden_fields=SCOPE, secret_fields=SECRET)
    guards.contains_clause(
        "x",
        ["url", "summary", "end_user.userId", "_id"],
        forbidden_fields=SCOPE,
        secret_fields=SECRET,
    )


def test_a_regex_is_still_refused_in_a_filter() -> None:
    # Search is the only way text becomes a pattern, and it escapes it. A caller cannot bring its own.
    bad({"a": {"$regex": "x"}}, "operator \\$regex is not allowed")
    bad({"a": {"$regex": "x", "$options": "i"}}, "operator \\$regex is not allowed")
    bad({"$text": {"$search": "x"}}, "not allowed at the top")


# --- properties: what must hold for any input ----------------------------------------------------

SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-3, 3),
    st.floats(allow_nan=False, allow_infinity=False, width=16),
    st.text(max_size=5),
    st.binary(max_size=3),
)
OPERATOR_NAMES = sorted(guards._VALUE_OPS | FORBIDDEN_ANYWHERE | {"$regex", "$mod", "$bogus"})
FIELDS = [
    "a",
    "b",
    "a.b",
    "_id",
    "status",
    "org_id",
    "project_id",
    "org_id.x",
    "token_hash",
    "token_hash.x",
    "sink",
    "sink.kind",
    "sink.secret_enc",
]
TREE_KEYS = st.one_of(st.sampled_from(OPERATOR_NAMES), st.sampled_from(FIELDS + ["", "$"]))

trees = st.recursive(
    SCALARS,
    lambda kids: st.one_of(
        st.lists(kids, max_size=3), st.dictionaries(TREE_KEYS, kids, max_size=3)
    ),
    max_leaves=10,
)
hostile_filters = st.dictionaries(TREE_KEYS, trees, max_size=4)

# Mostly well-formed filters, so a good share of examples are accepted and reach the oracle.
conditions = st.one_of(
    SCALARS,
    st.dictionaries(
        st.sampled_from(["$eq", "$ne", "$gt", "$gte", "$lt", "$lte"]),
        SCALARS,
        min_size=1,
        max_size=2,
    ),
    st.lists(SCALARS, max_size=3).map(lambda xs: {"$in": xs}),
    st.booleans().map(lambda b: {"$exists": b}),
)
leaf_filters = st.dictionaries(st.sampled_from(FIELDS), conditions, max_size=3)
logical_filters = st.recursive(
    leaf_filters,
    lambda kids: st.dictionaries(
        st.sampled_from(["$or", "$and", "$nor"]),
        st.lists(kids, min_size=1, max_size=3),
        min_size=1,
        max_size=2,
    ),
    max_leaves=6,
)

PROPERTY = settings(
    max_examples=400,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)


def keys_anywhere(node: Any) -> Iterator[Any]:
    if isinstance(node, Mapping):
        for key, value in node.items():
            yield key
            yield from keys_anywhere(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from keys_anywhere(item)


def field_conditions(filter_: Mapping[str, Any]) -> Iterator[tuple[str, Any]]:
    """The (field, condition) pairs of a filter, looking through $and / $or / $nor."""
    for key, value in filter_.items():
        if key in ("$and", "$or", "$nor"):
            for sub in value:
                yield from field_conditions(sub)
        else:
            yield key, value


def overlaps(path: str, secret: str) -> bool:
    return path == secret or path.startswith(secret + ".") or secret.startswith(path + ".")


@PROPERTY
@given(st.one_of(hostile_filters, logical_filters))
def test_property_a_filter_is_refused_cleanly_or_it_is_safe(filter_: dict[str, Any]) -> None:
    try:
        checked = guards.check_filter(filter_, forbidden_fields=SCOPE, secret_fields=SECRET)
    except TenancyViolation:
        return  # refused: always acceptable
    assert checked == filter_
    # nothing that reaches the server contains a forbidden operator, at any depth
    assert not set(map(str, keys_anywhere(checked))) & FORBIDDEN_ANYWHERE
    for field, condition in field_conditions(checked):
        assert isinstance(field, str)
        assert not field.startswith("$")
        assert field.split(".", 1)[0] not in SCOPE
        if any(overlaps(field, secret) for secret in SECRET):
            assert field in SECRET  # the secret's own path, never a parent or a child of it
            assert isinstance(condition, str)
            assert condition


@PROPERTY
@given(logical_filters)
def test_property_the_oracle_is_not_vacuous(filter_: dict[str, Any]) -> None:
    """Well-formed filters that avoid scope and secret fields are accepted, so the property above has teeth."""
    touches = any(
        field.split(".", 1)[0] in SCOPE or any(overlaps(field, s) for s in SECRET)
        for field, _ in field_conditions(filter_)
    )
    if touches:
        return
    assert guards.check_filter(filter_, forbidden_fields=SCOPE, secret_fields=SECRET) == filter_


sort_items = st.one_of(
    st.tuples(
        st.sampled_from(FIELDS + ["$natural", ""]),
        st.sampled_from([1, -1, 0, 2, True, False, None, "asc"]),
    ),
    st.integers(),
    st.text(max_size=3),
    st.lists(st.integers(), max_size=3).map(tuple),
)


@PROPERTY
@given(st.lists(sort_items, max_size=4))
def test_property_a_sort_never_orders_by_a_secret(sort: list[Any]) -> None:
    try:
        checked = guards.check_sort(sort, secret_fields=SECRET)
    except TenancyViolation:
        return
    assert checked is not None
    for field, direction in checked:
        assert not field.startswith("$")
        assert direction in (1, -1)
        assert not isinstance(direction, bool)
        assert not any(overlaps(field, secret) for secret in SECRET)


projection_values = st.one_of(
    st.sampled_from([0, 1, True, False]),
    st.integers(-2, 3),
    st.text(max_size=3),
    st.dictionaries(st.sampled_from(["$literal"]), st.integers(), max_size=1),
)
projections = st.one_of(
    st.none(),
    st.dictionaries(
        st.sampled_from(
            ["_id", "a", "b", "sink", "sink.kind", "sink.secret_enc", "token_hash", "$x"]
        ),
        projection_values,
        max_size=4,
    ),
)
reveals = st.lists(
    st.sampled_from(["token_hash", "sink.secret_enc", "a", "sink"]), max_size=2, unique=True
)


@PROPERTY
@example(projection={"_id": 1}, reveal=[])  # an id-only inclusion, which Hypothesis rarely draws
@example(projection={"_id": 0}, reveal=[])
@example(projection={"_id": 1, "a": 0}, reveal=[])
@given(projections, reveals)
def test_property_a_projection_never_returns_a_hidden_secret(
    projection: dict[str, Any] | None, reveal: list[str]
) -> None:
    try:
        result = guards.build_projection(projection, secret_fields=SECRET, reveal=reveal)
    except TenancyViolation:
        return
    hidden = SECRET - set(reveal)
    if result is None:
        assert not hidden
        return
    assert result, "an empty projection would come back from PyMongo as {'_id': 1}"
    assert all(isinstance(v, (bool, int)) and v in (0, 1) for v in result.values())
    included = [k for k, v in result.items() if k != "_id" and v]
    if included:
        # an inclusion projection returns only what it lists, so none of that may be a hidden secret
        assert not any(overlaps(k, secret) for k in included for secret in hidden)
    elif set(result) == {"_id"} and result["_id"]:
        # `{"_id": 1}` alone is an inclusion of the id: the server returns nothing else
        pass
    else:
        # an exclusion projection returns everything it does not name, so each hidden secret is named
        assert all(result.get(secret) == 0 for secret in hidden)
        assert result.get("_id", 0) == 0, "`_id: 1` beside exclusions must have been dropped"


update_docs = st.dictionaries(
    st.sampled_from(sorted(UPDATE_OPS) + ["$rename", "$bogus", "$where", "a"]),
    st.dictionaries(
        st.sampled_from(
            ["a", "b.c", "_id", "org_id", "project_id.x", "created_at", "prefix", "$x", ""]
        ),
        trees,
        max_size=3,
    ),
    max_size=3,
)


@PROPERTY
@given(update_docs, st.booleans())
def test_property_an_update_never_touches_tenancy_or_immutable_fields(
    doc: dict[str, Any], upsert: bool
) -> None:
    try:
        checked = update(doc, upsert=upsert)
    except TenancyViolation:
        return
    assert checked
    assert not set(map(str, keys_anywhere(checked))) & FORBIDDEN_ANYWHERE
    for op, body in checked.items():
        assert op in UPDATE_OPS
        for path in body:
            root = path.split(".", 1)[0]
            assert root not in PROTECTED
            assert not path.startswith("$")
            if root in IMMUTABLE:
                assert op == "$setOnInsert"
                assert upsert


stages = st.one_of(
    st.dictionaries(
        st.sampled_from(
            sorted(guards.PIPELINE_STAGES) + ["$lookup", "$out", "$merge", "$facet", "$bogus"]
        ),
        trees,
        min_size=1,
        max_size=2,
    ),
    st.just({"$match": {"status": "ended"}}),
    st.just({"$limit": 5}),
)


@PROPERTY
@given(st.lists(stages, max_size=6))
def test_property_a_pipeline_has_only_allowed_stages_and_no_forbidden_operator(
    stages_: list[dict[str, Any]],
) -> None:
    try:
        checked = guards.check_pipeline(stages_, forbidden_fields=SCOPE, secret_fields=SECRET)
    except TenancyViolation:
        return
    for stage in checked:
        ((name, body),) = stage.items()
        assert name in guards.PIPELINE_STAGES
        assert not set(map(str, keys_anywhere(body))) & FORBIDDEN_ANYWHERE


# What the escaped pattern may hold: any character but the special ones, or a backslash and a symbol (which
# PCRE reads as that symbol, never as a class like \d). Nothing here shares code with the guard.
LITERAL = re.compile(r"(?:[^\\^$.*+?()\[\]{}|]|\\[^A-Za-z0-9])*")


@PROPERTY
@given(st.text(alphabet=st.characters(blacklist_categories=("Cc", "Cs")), min_size=1, max_size=100))
def test_property_search_text_only_ever_matches_itself(text: str) -> None:
    pattern = guards.contains_clause(text, ["a"])["$or"][0]["a"]["$regex"]
    assert LITERAL.fullmatch(pattern)  # no operator, no class, no group, no alternation
    assert re.fullmatch(pattern, text)  # and it does match the text
