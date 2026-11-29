"""
Properties of the code that takes untrusted input from the widget and the URL bar, over the whole input domain
instead of a few hand-picked cases: the `/end` sanitizers (app/routes/sdk.py), the URL mask (app/urls.py), card
redaction (app/privacy.py) and pagination cursors (app/pagination.py).

What has to hold:

- whatever a client sends, the sanitized `/end` payload can be stored (MongoDB has no integer above 2^63 - 1) and
  is bounded, so a hostile body never turns into a 500 that leaves the session unended;
- a stored URL never carries a query, credentials, whitespace or a card number, and masking twice is masking once;
- redaction leaves no card number behind and is idempotent;
- a cursor is either one the server made or a 422 `invalid_cursor`, never anything else.
"""

import base64
import json
import math
import re
import string
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import bson
import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from app import pagination
from app.privacy import _CARD_RUN, _is_card, luhn, redact_card_numbers, redact_then_cut
from app.routes.sdk import (
    _clean_clicks,
    _clean_console_entries,
    _clean_navigations,
    _clean_network_entries,
    _number,
    clean_usage,
)
from app.tenancy.errors import Invalid
from app.urls import mask_url

PROPERTY = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])

# --- strategies -------------------------------------------------------------------------------------

# The numbers a JSON body can hold once Python has parsed it: any int (JSON has no limit), any float
# (`1e999` parses as inf), with the edges that matter weighted in.
numbers = st.one_of(
    st.integers(),
    st.integers(min_value=2**63 - 2, max_value=2**64 + 2),
    st.integers(min_value=-(2**64), max_value=-(2**63) + 2),
    st.integers(min_value=10**300, max_value=10**400),
    st.floats(allow_nan=True, allow_infinity=True),
)
scalars = st.one_of(st.none(), st.booleans(), numbers, st.text(max_size=40))
json_values = st.recursive(
    scalars,
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=20,
)


def entries(fields: dict[str, st.SearchStrategy[Any]]) -> st.SearchStrategy[Any]:
    """A list of entries as a client might send them: mostly the right keys with any values, some junk."""
    shaped = st.fixed_dictionaries({}, optional={k: v | json_values for k, v in fields.items()})
    return st.one_of(json_values, st.lists(shaped | json_values, max_size=12))


CARD = "4111 1111 1111 1111"
hosts = st.sampled_from(
    ["shop.example", "a.b.example", "127.0.0.1", "[::1]", "xn--bcher-kva.example"]
)
url_texts = st.one_of(
    st.text(max_size=60),
    st.builds(
        "{}://{}{}{}{}{}{}".format,
        st.sampled_from(["http", "https", "HTTPS", "javascript", "data", "ftp", ""]),
        st.sampled_from(["", "user@", "user:secret@", "a@b@", ":pw@"]),
        hosts,
        st.sampled_from(["", ":443", ":8080"]),
        st.text(
            alphabet=string.ascii_letters + string.digits + "/-._~%!$&'()*+,;=:@ ", max_size=30
        ),
        st.sampled_from(["", "?token=abc", "?email=a@b.example&x=1", f"?card={CARD}"]),
        st.sampled_from(["", "#top", "#/settings", "#!/a/b?secret=1", f"#/cards/{CARD}"]),
    ),
    st.builds(
        lambda path: f"https://shop.example/{path}",
        st.sampled_from(
            [
                f"cards/{CARD.replace(' ', '')}/edit",
                f"pay/{CARD.replace(' ', '-')}",
                "orders/1700000000000",  # a millisecond timestamp is not a card
            ]
        ),
    ),
)


def storable(value: Any) -> None:
    """MongoDB would accept this: BSON encodes it (ints must fit in 64 bits)."""
    bson.encode({"value": value})


def finite_number(value: Any) -> bool:
    """A finite double (any size: BSON stores it), or an int that fits in 64 bits."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return -(2**63) <= value < 2**63
    return isinstance(value, float) and math.isfinite(value)


def has_card(text: str) -> bool:
    return any(_is_card(m.group()) for m in _CARD_RUN.finditer(text))


# --- the /end sanitizers -----------------------------------------------------------------------------


@PROPERTY
@given(value=numbers | scalars)
@example(value=2**63)
@example(value=10**400)
def test_a_number_from_the_client_is_always_one_mongodb_can_store(value: Any):
    cleaned = _number(value)
    assert finite_number(cleaned)
    storable(cleaned)


@PROPERTY
@given(value=json_values)
@example(value={"tokens": {"input": 2**64}})
@example(value={"seconds": 10**400})
def test_usage_is_small_finite_numbers_only(value: Any):
    cleaned = clean_usage(value)
    if cleaned is None:
        return
    storable(cleaned)

    def walk(node: dict, depth: int) -> None:
        assert depth <= 4 and len(node) <= 30
        for key, child in node.items():
            assert isinstance(key, str) and len(key) <= 40
            if isinstance(child, dict):
                walk(child, depth + 1)
            else:
                assert finite_number(child), child

    walk(cleaned, 0)


@PROPERTY
@given(
    value=entries(
        {"level": st.text(max_size=30), "message": st.text(max_size=1200), "at": numbers}
    ),
    limit=st.sampled_from([50, 100]),
)
@example(value=[{"level": "error", "message": f"paid with {CARD}", "at": 2**63}], limit=50)
def test_console_entries_are_bounded_redacted_and_storable(value: Any, limit: int):
    cleaned = _clean_console_entries(value, limit)
    storable(cleaned)
    assert len(cleaned) <= limit
    for entry in cleaned:
        assert set(entry) == {"level", "message", "at"}
        assert isinstance(entry["level"], str) and len(entry["level"]) <= 20
        assert isinstance(entry["message"], str) and len(entry["message"]) <= 1000
        assert not has_card(entry["message"])
        assert finite_number(entry["at"])


@PROPERTY
@given(
    value=entries({"selector": st.text(max_size=250), "text": st.text(max_size=150), "at": numbers})
)
@example(value=[{"selector": "button#pay", "text": CARD, "at": 2**64}])
def test_clicks_are_bounded_redacted_and_storable(value: Any):
    cleaned = _clean_clicks(value)
    storable(cleaned)
    assert len(cleaned) <= 10
    for click in cleaned:
        assert len(click["selector"]) <= 200 and len(click["text"]) <= 100
        assert not has_card(click["text"])
        assert finite_number(click["at"])


@PROPERTY
@given(
    value=entries(
        {
            "type": st.sampled_from(["fetch", "xhr", "beacon"]),
            "method": st.text(max_size=12),
            "url": url_texts,
            "status": numbers,
            "durationMs": numbers,
            "at": numbers,
        }
    ),
    limit=st.sampled_from([50, 100]),
)
@example(
    value=[{"url": "https://user:secret@api.example/v1/me?token=x#frag", "status": 200, "at": 1}],
    limit=100,
)
@example(value=[{"url": f"https://api.example/cards/{CARD}", "status": 402, "at": 1}], limit=100)
@example(value=[{"url": "https://api.example/x", "status": 200, "at": 2**63}], limit=100)
def test_network_entries_never_carry_credentials_queries_or_card_numbers(value: Any, limit: int):
    cleaned = _clean_network_entries(value, limit)
    storable(cleaned)
    assert len(cleaned) <= limit
    for entry in cleaned:
        assert entry["type"] in ("fetch", "xhr")
        assert len(entry["method"]) <= 10 and entry["method"] == entry["method"].upper()
        url = entry["url"]
        assert len(url) <= 300 and "?" not in url and "#" not in url
        assert "@" not in urlsplit(url).netloc, url
        assert not has_card(url), url
        assert isinstance(entry["status"], int) and 0 <= entry["status"] <= 999
        assert 0 <= entry["durationMs"] <= 3_600_000
        assert finite_number(entry["at"])


@PROPERTY
@given(
    value=entries(
        {"url": url_texts, "from": url_texts, "title": st.text(max_size=400), "at": numbers}
    )
)
@example(value=[{"url": f"https://shop.example/#/cards/{CARD}", "from": "", "title": "", "at": 1}])
def test_navigations_are_masked_bounded_and_storable(value: Any):
    cleaned = _clean_navigations(value)
    storable(cleaned)
    assert len(cleaned) <= 30
    for entry in cleaned:
        for key in ("url", "from"):
            assert entry[key] == mask_url(entry[key]), entry  # already masked
            assert "?" not in entry[key] and not has_card(entry[key])
        assert len(entry["title"]) <= 300
        assert finite_number(entry["at"])


# --- the URL mask ------------------------------------------------------------------------------------


@PROPERTY
@given(value=url_texts | json_values)
@example(value="https://user:secret@shop.example/a?b=c#d")
@example(value=f"https://shop.example/cards/{CARD.replace(' ', '')}")
@example(value=f"https://shop.example/#/cards/{CARD}")
def test_a_masked_url_has_no_query_credentials_whitespace_or_card_number(value: Any):
    masked = mask_url(value)
    assert isinstance(masked, str) and len(masked) <= 2048
    assert "?" not in masked
    assert not any(c.isspace() or ord(c) < 32 for c in masked)
    parts = urlsplit(masked)
    assert parts.scheme in ("", "http", "https")
    assert "@" not in parts.netloc
    if parts.fragment:
        assert re.match(r"^!?/", parts.fragment), masked
    assert not has_card(masked), masked


@PROPERTY
@given(value=url_texts)
@example(value="HTTP://@")
@example(value="https://user:pw@/account")
@example(value="http:////evil.example/x")
def test_masking_twice_is_masking_once(value: str):
    once = mask_url(value)
    assert mask_url(once) == once
    # What is kept is a URL with a host, or a path that cannot be read as one ("//host/x").
    assert not once.startswith("//") and not re.match(r"^https?://(/|$)", once), once


@PROPERTY
@given(path=st.text(alphabet=string.ascii_letters + string.digits + "/-_.", max_size=40))
def test_the_path_and_origin_survive_the_mask(path: str):
    """The mask removes what it must and nothing else: the page a ticket points at stays the same page."""
    url = f"https://shop.example/{path}"
    assert mask_url(f"{url}?q=1#frag") == url


# --- card redaction ----------------------------------------------------------------------------------


def luhn_complete(prefix: str) -> str:
    """`prefix` plus the check digit that makes it Luhn-valid."""
    for check in "0123456789":
        if luhn(prefix + check):
            return prefix + check
    raise AssertionError("unreachable")


cards = st.builds(
    lambda first, rest: luhn_complete(first + rest),
    st.sampled_from("23456"),
    st.text(alphabet=string.digits, min_size=11, max_size=17),
)


def spaced(card: str, sep: str) -> str:
    return sep.join(card[i : i + 4] for i in range(0, len(card), 4))


@PROPERTY
@given(
    before=st.text(alphabet=string.ascii_letters + " :,.", max_size=20),
    card=cards,
    sep=st.sampled_from(["", " ", "-"]),
    after=st.text(alphabet=string.ascii_letters + " :,.", max_size=20),
)
def test_every_card_number_is_redacted_however_it_is_written(
    before: str, card: str, sep: str, after: str
):
    text = before + spaced(card, sep) + after
    redacted = redact_card_numbers(text)
    assert card not in re.sub(r"[ -]", "", redacted)
    assert redacted == before + "[REDACTED]" + after


@PROPERTY
@given(text=st.text(max_size=200) | st.text(alphabet=string.digits + " -x", max_size=60))
def test_redaction_is_idempotent_leaves_no_card_and_never_grows_the_text(text: str):
    once = redact_card_numbers(text)
    assert redact_card_numbers(once) == once
    assert not has_card(once)
    assert len(once) <= len(text)


@PROPERTY
@given(text=st.text(alphabet=string.ascii_letters + string.punctuation + " ", max_size=200))
def test_text_without_digits_is_never_touched(text: str):
    assert redact_card_numbers(text) == text


# The texts from the client that the server cuts to a length, with that length.
CUTS = [
    ("click text", lambda text: _clean_clicks([{"text": text}])[0]["text"], 100),
    (
        "console message",
        lambda text: _clean_console_entries([{"message": text}], 1)[0]["message"],
        1000,
    ),
    ("navigation title", lambda text: _clean_navigations([{"title": text}])[0]["title"], 300),
]


@PROPERTY
@given(
    cut=st.sampled_from(CUTS),
    card=cards,
    sep=st.sampled_from(["", " ", "-"]),
    lead=st.integers(min_value=-5, max_value=40),
)
@example(cut=CUTS[0], card="4111111111111111", sep=" ", lead=10)
def test_a_cut_never_leaves_the_start_of_a_card_number_behind(
    cut: Any, card: str, sep: str, lead: int
):
    """
    A card number that starts `lead` characters before the length bound is cut through by it, and must still
    leave none of its digits: the first twelve of a card number are not something to keep. The filler has no
    digit, so any digit kept came from the card (inside the bound it is redacted, past it it is cut away).
    """
    name, clean, limit = cut
    kept = clean("x" * (limit - lead) + spaced(card, sep) + " was declined")
    assert not re.search(r"\d", kept), (name, kept[-40:])


def every_digit(card: str, sep: str) -> str:
    """The longest way to write a card number, a separator between each two digits: 37 characters for 19."""
    return sep.join(card)


# Card numbers, written every way redaction accepts, between filler with no digit in it.
card_texts = st.lists(
    st.one_of(
        st.builds(spaced, cards, st.sampled_from(["", " ", "-"])),
        st.builds(every_digit, cards, st.sampled_from([" ", "-"])),
        st.text(alphabet=string.ascii_letters + " :,.", min_size=1, max_size=40),
    ),
    max_size=60,
).map(" ".join)


@PROPERTY
@given(text=card_texts, max_len=st.integers(min_value=0, max_value=400))
@example(text="4242 4242 4242 4242 " * 6 + "5555 5555 5555 4444 paid", max_len=100)
def test_a_cut_keeps_what_redacting_the_whole_text_would(text: str, max_len: int):
    """
    redact_then_cut reads only as much of the text as can reach the cut, and redacting shortens what it read (a
    card number of up to 37 characters becomes [REDACTED]). However many card numbers come before the cut, what
    it keeps is what redacting the whole text and then cutting would keep.
    """
    assert redact_then_cut(text, max_len) == redact_card_numbers(text)[:max_len]


@pytest.mark.parametrize(("name", "clean", "limit"), CUTS)
@pytest.mark.parametrize("written", [spaced, every_digit])
def test_card_numbers_before_the_cut_do_not_pull_a_cut_one_into_what_is_kept(
    name: str, clean: Any, limit: int, written: Any
):
    """
    Seven card numbers in a row, at every offset from the start of the text to past the cut. Redaction shortens
    each, so the end of what is read can fall inside what is kept, and cut through one of them there: no digit
    of any of them may be kept.
    """
    # A comma between them: written a digit at a time and joined by a space, they would be one run of digits.
    run = ", ".join(written(card, " ") for card in ["4242424242424242"] * 6 + ["5555555555554444"])
    leaks = []
    for pad in range(limit + 40):
        kept = clean("x" * pad + run + " paid")
        if re.search(r"\d", kept):
            leaks.append((pad, kept[-30:]))
    assert leaks == [], name


# --- pagination cursors ------------------------------------------------------------------------------

offsets = st.integers(min_value=-(24 * 60 - 1), max_value=24 * 60 - 1).map(
    lambda minutes: timezone(timedelta(minutes=minutes))
)
ids = st.from_regex(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


@PROPERTY
@given(at=st.datetimes(timezones=st.just(UTC)), row_id=ids)
def test_a_cursor_the_server_made_reads_back_as_the_same_position(at: datetime, row_id: str):
    cursor = pagination.encode(at, row_id)
    assert re.fullmatch(r"[A-Za-z0-9_-]*", cursor)
    if len(cursor) <= 200:
        assert pagination.parse(None, cursor, default=10).after == (at, row_id)


def _b64(value: Any) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


forged = st.one_of(
    st.text(max_size=250),
    st.binary(max_size=150).map(_b64),
    json_values.map(_b64),
    st.tuples(
        st.one_of(
            st.datetimes(timezones=offsets).map(datetime.isoformat),
            st.datetimes().map(datetime.isoformat),
            st.text(max_size=30),
        ),
        st.one_of(ids, json_values),
    ).map(lambda pair: _b64(list(pair))),
)


@PROPERTY
@given(cursor=forged)
@example(cursor=_b64(["9999-12-31T23:59:59-23:59", "ses_x"]))
@example(cursor=_b64(["0001-01-01T00:00:00+23:59", "ses_x"]))
def test_any_cursor_is_a_position_or_invalid_cursor_and_nothing_else(cursor: str):
    try:
        page = pagination.parse(None, cursor, default=10)
    except Invalid as refused:
        assert refused.code == "invalid_cursor"
        return
    if cursor == "":
        assert page.after is None  # "" is the first page
        return
    assert page.after is not None
    at, row_id = page.after
    assert at.tzinfo is not None and at.utcoffset() == timedelta(0)
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", row_id)
    storable(at)


@pytest.mark.parametrize("seed", range(8))
def test_paging_a_list_with_many_ties_visits_every_row_once(seed: int):
    """
    The window and the filter together, on a model of the query (sort by date then id, filter, limit + 1):
    walking every page in either order yields every row exactly once, in order.
    """
    import random

    rng = random.Random(seed)
    base = datetime(2040, 1, 1, tzinfo=UTC)
    stamps = [base + timedelta(milliseconds=rng.randrange(4)) for _ in range(rng.randrange(1, 60))]
    rows = [{"_id": f"row_{i:04d}_{rng.randrange(10**6)}", "at": at} for i, at in enumerate(stamps)]

    def matches(row: dict, condition: dict) -> bool:
        if "$and" in condition:
            return all(matches(row, c) for c in condition["$and"])
        if "$or" in condition:
            return any(matches(row, c) for c in condition["$or"])
        ops = {"$lt": lambda a, b: a < b, "$lte": lambda a, b: a <= b, "$gt": lambda a, b: a > b}
        ops["$gte"] = lambda a, b: a >= b
        for field, want in condition.items():
            if isinstance(want, dict):
                if not all(ops[op](row[field], bound) for op, bound in want.items()):
                    return False
            elif row[field] != want:
                return False
        return True

    for newest_first in (True, False):
        ordered = sorted(rows, key=lambda r: (r["at"], r["_id"]), reverse=newest_first)
        limit = rng.randrange(1, 7)
        seen: list[str] = []
        cursor: str | None = None
        for _ in range(len(rows) + 2):
            page = pagination.parse(limit, cursor, default=10)
            condition = pagination.after_filter("at", page, newest_first=newest_first)
            fetched = [r for r in ordered if matches(r, condition)][: page.limit + 1]
            kept, cursor = pagination.window(fetched, page, "at")
            seen += [r["_id"] for r in kept]
            if cursor is None:
                break
        assert seen == [r["_id"] for r in ordered]
