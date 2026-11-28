"""
The origin normaliser (app/tenancy/origins.py).

It decides which pages may use a pilot's key, and the dashboard that stores the list and the data plane
that reads it must agree on every spelling. So each refusal is paired with the same origin spelled so that
it is accepted: a rule that refused everything would pass a test that only looks for refusals.

The source of this file is plain ASCII. A character outside ASCII is written as a named escape (a
backslash, N and braces round the Unicode name), so no editor, formatter or tool that handles the file can
change which character a row stands for, and the invisible ones can be read.
"""

import re
from typing import Any
from urllib.parse import urlsplit

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st
from pymongo.errors import WriteError
from tenancy_kit import project_doc

from app.db import Mongo
from app.db.ddl import CreateCollection
from app.db.migrations import m0001_init
from app.tenancy import Invalid, origins
from app.tenancy.limits import MAX_ALLOWED_ORIGINS, MAX_ORIGIN_LENGTH
from app.tenancy.origins import check_allowed_origins, normalize_origin, origin_allowed

DOCUMENT_VALIDATION_FAILURE = 121
SITE = "https://app.example.com"


def a_label(name: str) -> str:
    """The `xn--` spelling of an internationalised label, which is what a browser sends for it."""
    return "xn--" + name.encode("punycode").decode("ascii")


# --- the normal form ------------------------------------------------------------------------------

NORMALISED = [
    # the form itself is a fixed point
    (SITE, SITE),
    ("http://app.example.com", "http://app.example.com"),
    ("https://intranet", "https://intranet"),  # one label is a valid host
    ("https://my_app.example.com", "https://my_app.example.com"),  # browsers load pages from these
    ("https://my-app.example.com", "https://my-app.example.com"),
    ("https://_app.example.com", "https://_app.example.com"),
    ("https://app_.example.com", "https://app_.example.com"),
    ("https://a-b.c-d.example", "https://a-b.c-d.example"),
    ("https://a.b.c", "https://a.b.c"),
    ("https://123.example.com", "https://123.example.com"),  # digits first is no address
    ("https://3m.com", "https://3m.com"),
    ("https://1.2.3.4.example", "https://1.2.3.4.example"),  # a name, not an address
    (
        "https://ab--cd.example.com",
        "https://ab--cd.example.com",
    ),  # hyphens, but not the xn-- prefix
    ("https://axn--b.example.com", "https://axn--b.example.com"),  # the prefix must start the label
    ("http://localhost:3000", "http://localhost:3000"),
    ("http://127.0.0.1:3000", "http://127.0.0.1:3000"),
    ("https://255.255.255.255", "https://255.255.255.255"),
    ("https://example.com:65535", "https://example.com:65535"),
    # case
    ("HTTPS://APP.Example.COM", SITE),
    ("Https://app.example.com", SITE),
    # the one slash that carries no information
    ("https://app.example.com/", SITE),
    # default ports go, other ports stay (and stay for the other scheme)
    ("https://app.example.com:443", SITE),
    ("http://app.example.com:80", "http://app.example.com"),
    ("http://app.example.com:443", "http://app.example.com:443"),
    ("https://app.example.com:80", "https://app.example.com:80"),
    ("https://app.example.com:8443/", "https://app.example.com:8443"),
    # an internationalised name is written the way a browser sends it, in punycode
    ("https://xn--bcher-kva.example", "https://xn--bcher-kva.example"),
    ("https://XN--BCHER-KVA.Example", "https://xn--bcher-kva.example"),
    ("https://www.xn--bcher-kva.example", "https://www.xn--bcher-kva.example"),
    ("https://example.xn--p1ai", "https://example.xn--p1ai"),  # a top-level domain can be one
    ("https://xn--r8jz45g.jp", "https://xn--r8jz45g.jp"),
    ("https://xn--e28h.example", "https://xn--e28h.example"),
    ("https://xn--strae-oqa.de", "https://xn--strae-oqa.de"),
    ("https://xn--hxarsa0b.gr", "https://xn--hxarsa0b.gr"),
    ("https://xn--pple-43d.com", "https://xn--pple-43d.com"),
]


@pytest.mark.parametrize(("given_form", "normal"), NORMALISED)
def test_an_origin_comes_out_in_its_normal_form(given_form: str, normal: str) -> None:
    assert normalize_origin(given_form) == normal


@pytest.mark.parametrize("normal", sorted({normal for _, normal in NORMALISED}))
def test_the_normal_form_is_its_own_normal_form(normal: str) -> None:
    assert normalize_origin(normal) == normal


# Names that the standard library's IDNA codec (the 2003 rules) turns into a different site's name, where
# browsers keep them apart. Each row: what an admin might type, what a browser sends for it, and the label
# of the other site the old rules would have reached.
GREEK = (
    "\N{GREEK SMALL LETTER EPSILON}\N{GREEK SMALL LETTER LAMDA}\N{GREEK SMALL LETTER LAMDA}"
    "\N{GREEK SMALL LETTER ALPHA WITH TONOS}"
)
DEVIATIONS = [
    ("stra\N{LATIN SMALL LETTER SHARP S}e", "xn--strae-oqa", "strasse"),
    (
        GREEK + "\N{GREEK SMALL LETTER FINAL SIGMA}",
        "xn--hxarsa0b",
        a_label(GREEK + "\N{GREEK SMALL LETTER SIGMA}"),
    ),
    ("a\N{ZERO WIDTH JOINER}b", "xn--ab-m1t", "ab"),
    ("a\N{ZERO WIDTH NON-JOINER}b", "xn--ab-j1t", "ab"),
]


@pytest.mark.parametrize(("typed", "sent", "confusable"), DEVIATIONS)
def test_a_name_the_old_rules_would_map_to_another_site_stays_apart_from_it(
    typed: str, sent: str, confusable: str
) -> None:
    assert a_label(typed) == sent  # the table's spelling is what the encoder makes of the name
    assert normalize_origin(f"https://{typed}.example") is None  # never guessed at
    # what the browser sends is accepted as it is, and it is not the other site
    assert normalize_origin(f"https://{sent}.example") == f"https://{sent}.example"
    assert normalize_origin(f"https://{confusable}.example") == f"https://{confusable}.example"
    assert normalize_origin(f"https://{sent}.example") != normalize_origin(
        f"https://{confusable}.example"
    )


def test_a_lookalike_is_another_site_not_the_one_it_imitates() -> None:
    cyrillic_apple = "\N{CYRILLIC SMALL LETTER A}pple"
    lookalike = f"https://{a_label(cyrillic_apple)}.com"
    assert lookalike == "https://xn--pple-43d.com"
    assert normalize_origin(lookalike) == lookalike
    assert normalize_origin("https://apple.com") == "https://apple.com"
    assert normalize_origin(lookalike) != normalize_origin("https://apple.com")


# --- what has no normal form ---------------------------------------------------------------------

REFUSED = [
    # (what is wrong, the refused text, the same origin without the defect)
    ("scheme is ftp", "ftp://app.example.com", SITE),
    ("scheme is file", "file:///app.example.com", SITE),
    ("scheme is an extension's", "chrome-extension://app.example.com", SITE),
    ("no scheme", "app.example.com", SITE),
    ("scheme-relative", "//app.example.com", SITE),
    ("one slash", "https:/app.example.com", SITE),
    ("no slashes", "https:app.example.com", SITE),
    ("a long s in the scheme", "http\N{LATIN SMALL LETTER LONG S}://app.example.com", SITE),
    ("the literal null", "null", SITE),
    ("empty", "", SITE),
    ("blank", "   ", SITE),
    ("a wildcard host", "https://*.example.com", SITE),
    ("a wildcard label", "https://app.*.com", SITE),
    ("a bare wildcard", "*", SITE),
    ("credentials", "https://user@app.example.com", SITE),
    ("credentials with a password", "https://user:pw@app.example.com", SITE),
    ("a second host after an at-sign", "https://app.example.com@evil.example", SITE),
    ("a port, then an at-sign", "https://app.example.com:443@evil.example", SITE),
    ("a path", "https://app.example.com/billing", SITE),
    ("two slashes", "https://app.example.com//", SITE),
    ("an empty query", "https://app.example.com/?", SITE),
    ("a query", "https://app.example.com?tab=1", SITE),
    ("an empty fragment", "https://app.example.com/#", SITE),
    ("a fragment", "https://app.example.com#top", SITE),
    ("a backslash", "https://app.example.com\\evil", SITE),
    ("a leading space", " https://app.example.com", SITE),
    ("a trailing space", "https://app.example.com ", SITE),
    ("a trailing newline", "https://app.example.com\n", SITE),
    ("a trailing CRLF", "https://app.example.com\r\n", SITE),
    ("a tab in the host", "https://app\t.example.com", SITE),
    ("a newline in the host", "https://app.\nexample.com", SITE),
    ("a NUL at the end", "https://app.example.com\x00", SITE),
    ("a NUL in the host", "https://app\x00.example.com", SITE),
    ("a DEL", "https://app.example.com\x7f", SITE),
    ("a space in the host", "https://app .example.com", SITE),
    ("a no-break space in the host", "https://app\N{NO-BREAK SPACE}.example.com", SITE),
    ("a trailing no-break space", "https://app.example.com\N{NO-BREAK SPACE}", SITE),
    ("a trailing line separator", "https://app.example.com\N{LINE SEPARATOR}", SITE),
    ("an empty port", "https://app.example.com:", SITE),
    ("port zero", "https://app.example.com:0", SITE),
    ("a port with a leading zero", "https://app.example.com:0443", SITE),
    ("a port over 65535", "https://app.example.com:65536", SITE),
    ("a five-digit port far over", "https://app.example.com:99999", SITE),
    ("a six-digit port", "https://app.example.com:123456", SITE),
    ("a negative port", "https://app.example.com:-1", SITE),
    ("a signed port", "https://app.example.com:+443", SITE),
    ("letters in the port", "https://app.example.com:44a", SITE),
    (
        "fullwidth digits in the port",
        "https://app.example.com:"
        "\N{FULLWIDTH DIGIT FOUR}\N{FULLWIDTH DIGIT FOUR}\N{FULLWIDTH DIGIT THREE}",
        SITE,
    ),
    ("a space in the port", "https://app.example.com: 443", SITE),
    ("two ports", "https://app.example.com:443:443", SITE),
    ("no host", "https://", SITE),
    ("a host that is a dot", "https://.", SITE),
    ("a leading dot", "https://.example.com", SITE),
    ("an empty label", "https://app..example.com", SITE),
    ("a trailing dot", "https://app.example.com.", SITE),
    ("a label that starts with a hyphen", "https://-app.example.com", SITE),
    ("a label that ends with a hyphen", "https://app-.example.com", SITE),
    ("a dollar sign", "https://app$.example.com", SITE),
    ("a percent escape", "https://app%2eexample.com", SITE),
    ("an IPv6 address", "https://[::1]", SITE),
    ("an IPv6 address with a port", "https://[::1]:3000", SITE),
    ("a name that ends in a number", "https://app.example.123", SITE),
    ("an IPv4 shorthand", "https://127.1", "https://127.0.0.1"),
    ("an IPv4 with three parts", "https://1.2.3", "https://1.2.3.4"),
    ("an IPv4 with five parts", "https://1.2.3.4.5", "https://1.2.3.4"),
    ("a bare number", "https://123", "https://1.2.3.4"),
    ("an IPv4 in hex", "https://0x7f.0.0.1", "https://127.0.0.1"),
    ("an IPv4 with a leading zero", "https://01.2.3.4", "https://1.2.3.4"),
    ("an IPv4 octet over 255", "https://256.1.1.1", "https://255.1.1.1"),
    (
        "a label of 64 characters",
        f"https://{'a' * 64}.example.com",
        f"https://{'a' * 63}.example.com",
    ),
    ("far more than the cap", f"https://{'a.' * 300}com", SITE),
    # anything outside ASCII, each beside the punycode spelling a browser sends for the same name
    (
        "an umlaut",
        "https://b\N{LATIN SMALL LETTER U WITH DIAERESIS}cher.example",
        "https://xn--bcher-kva.example",
    ),
    (
        "a capital umlaut",
        "https://B\N{LATIN CAPITAL LETTER U WITH DIAERESIS}CHER.Example",
        "https://xn--bcher-kva.example",
    ),
    (
        "a sharp s",
        "https://stra\N{LATIN SMALL LETTER SHARP S}e.de",
        "https://xn--strae-oqa.de",
    ),
    (
        "a final sigma",
        f"https://{GREEK}\N{GREEK SMALL LETTER FINAL SIGMA}.gr",
        "https://xn--hxarsa0b.gr",
    ),
    (
        "a zero width joiner",
        "https://a\N{ZERO WIDTH JOINER}b.example",
        "https://xn--ab-m1t.example",
    ),
    (
        "a zero width non-joiner",
        "https://a\N{ZERO WIDTH NON-JOINER}b.example",
        "https://xn--ab-j1t.example",
    ),
    ("an emoji", "https://\N{GRINNING FACE}.example", "https://xn--e28h.example"),
    (
        "kanji and kana",
        "https://\N{CJK UNIFIED IDEOGRAPH-4F8B}\N{HIRAGANA LETTER E}.jp",
        "https://xn--r8jz45g.jp",
    ),
    (
        "an ideographic full stop",
        "https://example\N{IDEOGRAPHIC FULL STOP}com",
        "https://example.com",
    ),
    ("a fullwidth letter", "https://\N{FULLWIDTH LATIN SMALL LETTER A}pp.example.com", SITE),
    (
        "a Cyrillic a",
        "https://\N{CYRILLIC SMALL LETTER A}pple.com",
        "https://xn--pple-43d.com",
    ),
    ("a Kelvin sign", "https://\N{KELVIN SIGN}.example", "https://k.example"),
    ("a soft hyphen", "https://ap\N{SOFT HYPHEN}p.example.com", SITE),
    # characters that become ASCII delimiters when a host is mapped, which would end the host early
    ("a fullwidth solidus", "https://app\N{FULLWIDTH SOLIDUS}.example.com", SITE),
    ("a fullwidth at-sign", "https://app\N{FULLWIDTH COMMERCIAL AT}.example.com", SITE),
    ("a fullwidth colon", "https://app\N{FULLWIDTH COLON}.example.com", SITE),
    ("a fullwidth question mark", "https://app\N{FULLWIDTH QUESTION MARK}.example.com", SITE),
    ("a fullwidth number sign", "https://app\N{FULLWIDTH NUMBER SIGN}.example.com", SITE),
    ("a fullwidth percent sign", "https://app\N{FULLWIDTH PERCENT SIGN}.example.com", SITE),
    ("a fullwidth reverse solidus", "https://app\N{FULLWIDTH REVERSE SOLIDUS}.example.com", SITE),
    ("a fullwidth bracket", "https://app\N{FULLWIDTH LEFT SQUARE BRACKET}.example.com", SITE),
    # an xn-- label has to be punycode, and punycode of an internationalised name
    ("punycode with nothing in it", "https://xn--.example.com", SITE),
    ("punycode of a plain ASCII name", "https://xn--a-.example.com", SITE),
    ("punycode of a longer ASCII name", "https://xn--abc-.example.com", SITE),
    ("punycode that is not the canonical spelling", "https://xn---a.example.com", SITE),
    ("punycode that stops short", "https://xn--9.example.com", SITE),
    ("punycode whose number never ends", "https://xn--zzzzzzzzzzzzzzzzzzzz.example.com", SITE),
    ("one bad label among good ones", "https://www.xn--.example.com", "https://www.example.com"),
]


@pytest.mark.parametrize(
    ("bad", "good"), [(bad, good) for _, bad, good in REFUSED], ids=[why for why, _, _ in REFUSED]
)
def test_what_has_no_normal_form_is_refused_and_its_clean_twin_is_not(bad: str, good: str) -> None:
    assert normalize_origin(bad) is None
    assert normalize_origin(good) == good  # the control: this refuses a defect, not everything


@pytest.mark.parametrize(
    "not_text", [None, 5, 1.5, True, b"https://app.example.com", [SITE], {SITE}]
)
def test_only_text_can_be_an_origin(not_text: object) -> None:
    assert normalize_origin(not_text) is None
    assert normalize_origin(SITE) == SITE


def test_a_label_may_be_63_characters_and_no_more() -> None:
    assert normalize_origin(f"https://{'a' * 63}.example.com") is not None
    assert normalize_origin(f"https://{'a' * 64}.example.com") is None


def test_a_name_that_only_looks_like_a_number_is_not_an_address() -> None:
    assert normalize_origin("https://1.2.3.4") == "https://1.2.3.4"
    assert normalize_origin("https://1.2.3.4a") == "https://1.2.3.4a"  # a name, not an address
    assert normalize_origin("https://a1.example") == "https://a1.example"


def origin_of_length(total: int, *, port: str = "") -> str:
    """A valid https origin of exactly `total` characters: labels of 63, one shorter one at the end."""
    host_chars = total - len("https://") - len(port)
    labels: list[str] = []
    while host_chars > 63:
        labels.append("a" * 63)
        host_chars -= 64  # the label and the dot after it
    labels.append("b" * host_chars)
    origin = f"https://{'.'.join(labels)}{port}"
    assert len(origin) == total
    return origin


def test_the_whole_origin_is_capped_at_the_length_the_database_allows() -> None:
    longest = origin_of_length(MAX_ORIGIN_LENGTH)
    assert normalize_origin(longest) == longest
    assert normalize_origin(origin_of_length(MAX_ORIGIN_LENGTH + 1)) is None


def test_the_port_counts_towards_that_length() -> None:
    longest = origin_of_length(MAX_ORIGIN_LENGTH, port=":8443")
    assert normalize_origin(longest) == longest
    assert normalize_origin(origin_of_length(MAX_ORIGIN_LENGTH + 1, port=":8443")) is None


def test_an_input_is_judged_after_normalising_not_before() -> None:
    """A long spelling of a short origin is fine: the default port and the slash are not kept."""
    spelled = origin_of_length(MAX_ORIGIN_LENGTH - 4) + ":443/"
    assert len(spelled) > MAX_ORIGIN_LENGTH
    assert normalize_origin(spelled) == origin_of_length(MAX_ORIGIN_LENGTH - 4)


def test_an_input_that_cannot_fit_after_normalising_is_refused_before_any_host_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The CORS preflight is public, so what it is asked is the attacker's to choose. Whatever normalising
    can drop (`:443` and a slash) is allowed for; beyond that the answer is no without looking at labels.
    """
    hosts_examined: list[str] = []
    real = origins._host_form

    def spy(host: str) -> str | None:
        hosts_examined.append(host)
        return real(host)

    monkeypatch.setattr(origins, "_host_form", spy)

    longest_spelling = origin_of_length(MAX_ORIGIN_LENGTH) + ":443/"
    assert normalize_origin(longest_spelling) == origin_of_length(MAX_ORIGIN_LENGTH)
    assert len(hosts_examined) == 1  # the control: the longest spelling that fits is examined

    hosts_examined.clear()
    assert normalize_origin(origin_of_length(MAX_ORIGIN_LENGTH + 1) + ":443/") is None
    assert normalize_origin(f"https://{'a.' * 5_000}com") is None
    assert hosts_examined == []


# --- properties, on origins that are mostly right and wrong in one place ---------------------------

RISKY = (
    "\N{FULLWIDTH SOLIDUS}\N{FULLWIDTH COMMERCIAL AT}\N{FULLWIDTH COLON}\N{FULLWIDTH QUESTION MARK}"
    "\N{FULLWIDTH NUMBER SIGN}\N{FULLWIDTH PERCENT SIGN}\N{FULLWIDTH REVERSE SOLIDUS}"
    "\N{FULLWIDTH LEFT SQUARE BRACKET}\N{FULLWIDTH RIGHT SQUARE BRACKET}\N{FULLWIDTH FULL STOP}"
    "\N{IDEOGRAPHIC FULL STOP}\N{LATIN SMALL LETTER SHARP S}\N{LATIN SMALL LETTER U WITH DIAERESIS}"
    "\N{CYRILLIC SMALL LETTER A}\N{FULLWIDTH LATIN SMALL LETTER E}\N{CJK UNIFIED IDEOGRAPH-4F8B}"
    "\N{NO-BREAK SPACE}\N{SOFT HYPHEN}\N{KELVIN SIGN}\N{ZERO WIDTH JOINER}"
    " ?#@/\\:%[]*$!'\"\x00\n\t"
)
host_text = st.text(
    alphabet=st.one_of(st.sampled_from("abcXYZ019-_."), st.sampled_from(RISKY)), max_size=40
)
port_text = st.one_of(
    st.just(""),
    st.integers(0, 70_000).map(lambda n: f":{n}"),
    st.text(alphabet=st.sampled_from("0123456789:+- a\N{FULLWIDTH DIGIT FOUR}"), max_size=7).map(
        lambda t: ":" + t
    ),
)
origins_in_the_wild = st.builds(
    lambda scheme, host, port, tail: f"{scheme}://{host}{port}{tail}",
    st.sampled_from(
        ["http", "https", "HTTP", "Https", "ftp", "http\N{LATIN SMALL LETTER LONG S}", ""]
    ),
    host_text,
    port_text,
    st.sampled_from(["", "/", "//", "?", "#", " ", "\n", "/x"]),
)
lone_surrogates = st.text(alphabet=st.characters(categories=["Cs"]), min_size=1, max_size=3)
# xn-- labels of any letters and digits, nearly all of which are not punycode of anything
punycode_like = st.from_regex(r"xn--[a-z0-9-]{0,59}", fullmatch=True)
anything = st.one_of(
    origins_in_the_wild,
    st.text(max_size=80),
    lone_surrogates,
    punycode_like.map(lambda label: f"https://{label}.example"),
)

CANONICAL = re.compile(r"https?://[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?(:[1-9][0-9]{0,4})?")


@settings(max_examples=800, deadline=None)
@given(anything)
def test_nothing_makes_it_raise_and_what_comes_out_is_canonical(text: str) -> None:
    normal = normalize_origin(text)
    if not text.isascii():
        assert normal is None  # nothing outside ASCII is ever guessed at
    if normal is None:
        return
    assert CANONICAL.fullmatch(normal)
    assert len(normal) <= MAX_ORIGIN_LENGTH
    assert normalize_origin(normal) == normal  # normalising twice changes nothing
    assert normalize_origin(normal.upper()) == normal  # case never matters
    assert normalize_origin(normal + "/") == normal  # nor does the one slash
    parts = urlsplit(normal)  # and a standard parser reads it as scheme and authority only
    assert (parts.path, parts.query, parts.fragment, parts.username) == ("", "", "", None)
    assert normal == f"{parts.scheme}://{parts.netloc}"
    default = {"http": 80, "https": 443}[parts.scheme]
    assert parts.port != default  # a default port is never kept


letters = st.from_regex(r"[a-zA-Z0-9_]([a-zA-Z0-9_-]{0,12}[a-zA-Z0-9_])?", fullmatch=True)
named_hosts = st.lists(letters, min_size=1, max_size=5).filter(
    lambda labels: (
        not labels[-1].isdigit() and not any(label.lower().startswith("xn--") for label in labels)
    )
)


@settings(max_examples=400, deadline=None)
@given(
    st.sampled_from(["http", "https"]),
    named_hosts,
    st.one_of(st.none(), st.integers(1, 65_535)),
    st.booleans(),
    st.booleans(),
)
def test_a_well_formed_origin_normalises_to_exactly_its_lower_cased_self(
    scheme: str, labels: list[str], port: int | None, upper: bool, slash: bool
) -> None:
    host = ".".join(labels)
    given_form = f"{scheme.upper() if upper else scheme}://{host.upper() if upper else host}"
    given_form += f":{port}" if port is not None else ""
    given_form += "/" if slash else ""
    kept = port is not None and port != {"http": 80, "https": 443}[scheme]
    expected = f"{scheme}://{host.lower()}" + (f":{port}" if kept else "")
    assert normalize_origin(given_form) == expected


octets = st.integers(0, 255)
bad_octets = st.integers(256, 999)


@settings(max_examples=200, deadline=None)
@given(st.tuples(octets, octets, octets, octets))
def test_a_dotted_quad_is_an_address_and_is_kept_as_it_is(quad: tuple[int, ...]) -> None:
    origin = f"https://{'.'.join(map(str, quad))}"
    assert normalize_origin(origin) == origin


@settings(max_examples=200, deadline=None)
@given(st.tuples(octets, octets, octets, octets), st.integers(0, 3), bad_octets)
def test_a_quad_with_an_octet_over_255_is_refused(
    quad: tuple[int, ...], position: int, bad: int
) -> None:
    broken = [*quad[:position], bad, *quad[position + 1 :]]
    assert normalize_origin(f"https://{'.'.join(map(str, broken))}") is None


# What an encoder makes of a name is what a browser sends for it, so every such label must be accepted:
# a rule that refused real spellings would shut real pilots out. (The first version of this check used
# the standard library's IDNA codec and refused the spelling browsers send for the sharp-s name.)
names_with_non_ascii = st.text(
    alphabet=st.one_of(
        st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789-"),
        st.characters(min_codepoint=0x80, exclude_categories=["Cs"]),
    ),
    min_size=1,
    max_size=10,
).filter(lambda name: not name.isascii())


@settings(max_examples=500, deadline=None)
@given(names_with_non_ascii)
@example("stra\N{LATIN SMALL LETTER SHARP S}e")
@example("b\N{LATIN SMALL LETTER U WITH DIAERESIS}cher")
@example("a\N{ZERO WIDTH JOINER}b")
def test_every_label_an_encoder_produces_is_accepted_as_it_is(name: str) -> None:
    label = a_label(name)
    assume(len(label) <= 63)
    for origin in (f"https://{label}.example", f"https://example.{label}"):
        assert normalize_origin(origin) == origin


@settings(max_examples=800, deadline=None)
@given(punycode_like)
def test_a_label_is_accepted_only_if_it_is_the_canonical_spelling_of_a_non_ascii_name(
    label: str,
) -> None:
    origin = f"https://{label}.example"
    normal = normalize_origin(origin)
    if normal is None:
        return
    assert normal == origin
    body = label.removeprefix("xn--")
    name = body.encode("ascii").decode("punycode")
    assert not name.isascii()
    assert name.encode("punycode").decode("ascii") == body


# --- origin_allowed ------------------------------------------------------------------------------

ALLOWED = [SITE, "https://admin.example.com:8443", "http://localhost:3000"]


@pytest.mark.parametrize(
    "header",
    [
        SITE,
        "HTTPS://App.Example.com",
        "https://app.example.com:443",
        "https://app.example.com/",  # the slash carries no information, so it is no other site
        "https://admin.example.com:8443",
        "http://localhost:3000",
    ],
)
def test_a_header_naming_a_listed_origin_is_allowed(header: str) -> None:
    assert origin_allowed(header, ALLOWED)


@pytest.mark.parametrize(
    "header",
    [
        "http://app.example.com",  # another scheme
        "https://app.example.com:8443",  # another port
        "https://admin.example.com",  # the right host without the listed port
        "https://www.app.example.com",  # a subdomain of a listed host
        "https://example.com",  # its parent
        "https://app.example.com.evil.example",  # a longer name that starts with it
        "https://evilapp.example.com",  # a name that ends with it
        "https://app.example.com@evil.example",
        "https://app.example.com/billing",
        "https://app.example.com\N{LINE SEPARATOR}",
        "null",
        "",
        None,
        5,
    ],
)
def test_anything_else_is_refused(header: object) -> None:
    assert not origin_allowed(header, ALLOWED)
    assert origin_allowed(SITE, ALLOWED)  # the control: the same list does allow a listed origin


def test_an_empty_list_allows_nothing() -> None:
    assert not origin_allowed(SITE, [])
    assert origin_allowed(SITE, [SITE])


def test_an_entry_that_is_not_in_normal_form_matches_nothing() -> None:
    """The preflight asks the database by exact value, so this must agree with it."""
    assert not origin_allowed(SITE, ["HTTPS://App.Example.com"])
    assert not origin_allowed("HTTPS://App.Example.com", ["HTTPS://App.Example.com"])
    assert origin_allowed("HTTPS://App.Example.com", [SITE])


def test_a_bare_string_is_not_a_list_of_origins() -> None:
    """`in` on a string searches its text, which would let a fragment of an entry match."""
    assert not origin_allowed(SITE, SITE)
    assert not origin_allowed(SITE, f"x{SITE}x")
    assert origin_allowed(SITE, (SITE,))  # any other collection works


# --- check_allowed_origins -----------------------------------------------------------------------


def test_a_valid_list_comes_back_normalised_in_order_without_repeats() -> None:
    assert check_allowed_origins(
        ["HTTPS://App.example.com/", "http://localhost:3000", "https://app.example.com:443", SITE]
    ) == [SITE, "http://localhost:3000"]


def test_an_empty_list_is_valid() -> None:
    assert check_allowed_origins([]) == []


def test_the_result_is_a_new_list() -> None:
    given_list = [SITE]
    result = check_allowed_origins(given_list)
    result.append("https://other.example")
    assert given_list == [SITE]


@pytest.mark.parametrize(
    "not_a_list", [None, SITE, (SITE,), {SITE}, {"origins": [SITE]}, 5, True, b"[]"]
)
def test_only_a_list_is_a_list_of_origins(not_a_list: object) -> None:
    with pytest.raises(Invalid) as refused:
        check_allowed_origins(not_a_list)
    assert (refused.value.code, refused.value.status) == ("invalid_origins", 422)
    assert check_allowed_origins([SITE]) == [SITE]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        5,
        "",
        "null",
        "*",
        "https://*.example.com",
        f"{SITE}/x",
        "https://stra\N{LATIN SMALL LETTER SHARP S}e.de",
    ],
)
def test_one_bad_entry_refuses_the_whole_list(bad: object) -> None:
    with pytest.raises(Invalid) as refused:
        check_allowed_origins([SITE, bad])
    assert refused.value.code == "invalid_origins"
    assert check_allowed_origins([SITE, "https://other.example"]) == [SITE, "https://other.example"]


def test_a_project_may_list_as_many_origins_as_the_database_allows_and_no_more() -> None:
    distinct = [f"https://site{n}.example.com" for n in range(MAX_ALLOWED_ORIGINS + 1)]
    assert check_allowed_origins(distinct[:MAX_ALLOWED_ORIGINS]) == distinct[:MAX_ALLOWED_ORIGINS]
    with pytest.raises(Invalid):
        check_allowed_origins(distinct)


def test_the_cap_counts_distinct_origins_not_spellings() -> None:
    """The control for the cap: repeats that collapse to the limit are fine."""
    spellings = [f"HTTPS://SITE{n}.example.com/" for n in range(MAX_ALLOWED_ORIGINS)]
    spellings += [f"https://site{n}.example.com:443" for n in range(MAX_ALLOWED_ORIGINS)]
    assert len(spellings) == 2 * MAX_ALLOWED_ORIGINS
    assert len(check_allowed_origins(spellings)) == MAX_ALLOWED_ORIGINS


# --- agreement with the database -------------------------------------------------------------------


def stored_origins_schema() -> dict[str, Any]:
    """`projects.allowed_origins` exactly as the migration declares it."""
    for step in m0001_init.STEPS:
        if isinstance(step, CreateCollection) and step.name == "projects":
            schema = step.validator["$jsonSchema"]
            return dict(schema["properties"]["allowed_origins"])
    raise AssertionError("the migration declares no projects collection")


def test_the_caps_are_the_ones_the_database_validates() -> None:
    schema = stored_origins_schema()
    assert schema["maxItems"] == MAX_ALLOWED_ORIGINS
    assert schema["items"]["maxLength"] == MAX_ORIGIN_LENGTH


async def test_the_database_takes_the_longest_normal_form_and_refuses_one_character_more(
    db: Mongo, raw: Any
) -> None:
    longest = origin_of_length(MAX_ORIGIN_LENGTH)
    assert normalize_origin(longest) == longest
    await raw.projects.insert_one(project_doc("org_a", "prj_a1", allowed_origins=[longest]))
    with pytest.raises(WriteError) as refused:
        await raw.projects.insert_one(
            project_doc("org_a", "prj_a2", allowed_origins=[longest + "a"])
        )
    assert refused.value.code == DOCUMENT_VALIDATION_FAILURE


async def test_a_spelling_the_dashboard_normalised_is_found_by_the_data_planes_exact_query(
    db: Mongo, raw: Any
) -> None:
    stored = check_allowed_origins(
        ["HTTPS://App.Example.com/", "http://localhost:3000", "https://xn--strae-oqa.de"]
    )
    await raw.projects.insert_one(project_doc("org_a", "prj_a1", allowed_origins=stored))

    async def project_allowing(header: str) -> Any:
        normal = normalize_origin(header)
        return await raw.projects.find_one({"status": "active", "allowed_origins": normal})

    for header in [SITE, "HTTPS://APP.EXAMPLE.COM", "https://app.example.com:443"]:
        found = await project_allowing(header)
        assert found is not None, header
        assert origin_allowed(header, found["allowed_origins"])
    found = await project_allowing(
        "https://xn--strae-oqa.de"
    )  # what browsers send for the sharp-s name
    assert found is not None
    for header in ["https://app.example.com:8443", "http://app.example.com", "null"]:
        assert await project_allowing(header) is None, header
        assert not origin_allowed(header, stored)
    # and the other site the old rules would have mapped it to is not allowed
    assert await project_allowing("https://strasse.de") is None
    assert not origin_allowed("https://strasse.de", stored)
