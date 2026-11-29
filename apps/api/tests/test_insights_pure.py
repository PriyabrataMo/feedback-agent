"""
The parts of the insights work that are plain functions: reading a User-Agent, blurring ids out of paths and errors, and
turning a finished session into a signature, and the `env` a session starts with. No database is needed.
"""

import pytest

from app.insights import facets
from app.insights import fingerprint as fp
from app.insights.ua import Agent, parse

CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/158.0.0.0 Safari/537.36"
)


@pytest.mark.parametrize(
    ("ua", "expected"),
    [
        (CHROME_MAC, Agent("Chrome", "158", "macOS", None, "desktop")),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36 Edg/120.0.2210.91",
            Agent("Edge", "120", "Windows", None, "desktop"),
        ),
        (
            "Mozilla/5.0 (Windows NT 6.1; WOW64; rv:52.0) Gecko/20100101 Firefox/52.0",
            Agent("Firefox", "52", "Windows", "7", "desktop"),
        ),
        (
            "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0",
            Agent("Firefox", "121", "Linux", None, "desktop"),
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like "
            "Gecko) Version/17.2 Safari/605.1.15",
            Agent("Safari", "17", "macOS", None, "desktop"),
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_13_6) AppleWebKit/605.1.15 (KHTML, like "
            "Gecko) Version/12.1 Safari/605.1.15",
            Agent("Safari", "12", "macOS", "10.13", "desktop"),
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, "
            "like Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
            Agent("Safari", "17", "iOS", "17", "mobile"),
        ),
        (
            "Mozilla/5.0 (iPad; CPU OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like "
            "Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
            Agent("Safari", "17", "iOS", "17", "tablet"),
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, "
            "like Gecko) CriOS/120.0.6099.119 Mobile/15E148 Safari/604.1",
            Agent("Chrome", "120", "iOS", "17", "mobile"),
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Mobile Safari/537.36",
            Agent("Chrome", "120", "Android", "14", "mobile"),
        ),
        (
            "Mozilla/5.0 (Linux; Android 13; SM-X700) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36",
            Agent("Chrome", "120", "Android", "13", "tablet"),
        ),
        (
            "Mozilla/5.0 (Linux; Android 13; SAMSUNG SM-S918B) AppleWebKit/537.36 (KHTML, like "
            "Gecko) SamsungBrowser/23.0 Chrome/115.0.0.0 Mobile Safari/537.36",
            Agent("Samsung Internet", "23", "Android", "13", "mobile"),
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36 OPR/106.0.0.0",
            Agent("Opera", "106", "Windows", None, "desktop"),
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; WOW64; Trident/7.0; rv:11.0) like Gecko",
            Agent("Internet Explorer", "11", "Windows", None, "desktop"),
        ),
        (
            "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36",
            Agent("Chrome", "120", "ChromeOS", None, "desktop"),
        ),
        ("", Agent("Other", None, "Other", None, "desktop")),
        ("curl/8.4.0", Agent("Other", None, "Other", None, "desktop")),
    ],
)
def test_a_user_agent_is_read_into_browser_os_and_device(ua: str, expected: Agent) -> None:
    assert parse(ua) == expected


def test_a_hostile_user_agent_is_bounded_and_never_raises() -> None:
    assert parse("Chrome/1 " + "a" * 100_000).browser in {"Chrome", "Other"}
    assert parse("\x00\xff\n" * 50).browser == "Other"


@pytest.mark.parametrize(
    ("path", "page"),
    [
        ("/", "/"),
        ("", "/"),
        ("/checkout", "/checkout"),
        ("/checkout/", "/checkout"),
        ("/orders/41", "/orders/:id"),
        ("/orders/41/edit", "/orders/:id/edit"),
        ("/u/9f1c2d3e-aaaa-bbbb-cccc-0123456789ab", "/u/:id"),
        ("/files/0123456789abcdef0123", "/files/:id"),
        ("/sessions/ses_0123456789abcdef", "/sessions/:id"),
        ("/s/Xk3jQ9aLp2mZr8TyW1vB4nCd", "/s/:id"),
        ("/docs/getting-started", "/docs/getting-started"),
        ("//", "/"),
    ],
)
def test_ids_in_a_path_are_one_page(path: str, page: str) -> None:
    assert fp.normalise_path(path) == page


def test_a_url_is_split_into_host_and_page_and_keeps_a_route_hash() -> None:
    assert fp.split_url("https://App.Example.com/orders/12") == ("app.example.com", "/orders/:id")
    assert fp.split_url("https://x.example.com/app#/settings/7") == (
        "x.example.com",
        "/app#/settings/:id",
    )
    assert fp.split_url("https://x.example.com/app#section") == ("x.example.com", "/app")
    assert fp.split_url("") == (None, None)
    assert fp.split_url(None) == (None, None)
    assert fp.split_url("http://[bad") == (None, None)


def test_errors_are_compared_without_their_numbers_ids_and_addresses() -> None:
    a = fp.normalise_error(
        "Request failed with status code 500\n    at fetch (https://a.test/x.js:1:2)"
    )
    assert a == "Request failed with status code #"
    assert fp.normalise_error("timed out after 3000ms") == fp.normalise_error("timed out after 5ms")
    assert (
        fp.normalise_error("Failed to load https://cdn.example.com/a.js?v=3")
        == "Failed to load <url>"
    )
    assert fp.normalise_error("no row 0123456789abcdef") == "no row <id>"
    assert fp.normalise_error("   \n  ") is None
    assert fp.normalise_error(None) is None
    assert len(fp.normalise_error("x" * 1000) or "") == fp.ERROR_MAX


def request(status: int, url: str = "https://app.example.com/api/orders/7", method: str = "post"):
    return {"type": "fetch", "method": method, "url": url, "status": status, "at": 1}


def test_a_signature_picks_the_request_and_error_seen_most_often() -> None:
    context = {
        "failedRequests": [request(500), request(404, "https://app.example.com/x"), request(500)],
        "consoleErrors": [
            {"level": "warn", "message": "deprecated", "at": 1},
            {"level": "error", "message": "TypeError: x is undefined", "at": 2},
            {"level": "error", "message": "Boom 12", "at": 3},
            {"level": "error", "message": "Boom 99", "at": 4},
        ],
    }
    assert fp.signature(context, "app.example.com") == {
        "request": "POST /api/orders/:id 500",
        "error": "Boom #",
    }


def test_a_tie_goes_to_the_latest_and_a_cross_origin_request_names_its_host() -> None:
    context = {
        "failedRequests": [
            request(500, "https://api.other.test/v1/a"),
            request(0, "https://app.example.com/api/b", "get"),
        ],
        "consoleErrors": [],
    }
    sig = fp.signature(context, "app.example.com")
    assert sig == {"request": "GET /api/b network error", "error": None}
    older = {"failedRequests": context["failedRequests"][:1]}
    assert fp.signature(older, "app.example.com")["request"] == "POST api.other.test/v1/a 500"


def test_a_session_without_a_context_or_with_junk_has_an_empty_signature() -> None:
    empty = {"request": None, "error": None}
    assert fp.signature(None, None) == empty
    assert fp.signature({}, None) == empty
    junk = {"failedRequests": "x", "consoleErrors": [1, None, {"level": "error"}]}
    assert fp.signature(junk, None) == empty
    assert fp.signature({"failedRequests": [request(200), request(301)]}, None) == empty


def test_a_session_env_keeps_what_the_server_saw_and_only_the_widget_values_that_fit() -> None:
    env = facets.session_env(
        CHROME_MAC,
        "https://app.example.com/orders/41?x=1",
        {
            "viewport": {"width": 1280, "height": 800},
            "language": "en-US",
            "release": "1.4.2",
            "environment": "Production",
        },
    )
    assert env == {
        "browser": "Chrome",
        "browserVersion": "158",
        "os": "macOS",
        "device": "desktop",
        "viewport": {"width": 1280, "height": 800},
        "language": "en-US",
        "release": "1.4.2",
        "environment": "production",
        "host": "app.example.com",
        "page": "/orders/:id",
    }
    hostile = facets.session_env(
        "",
        "",
        {"viewport": {"width": 0, "height": 1e9}, "language": "<script>", "release": "a b"},
    )
    assert hostile == {"browser": "Other", "os": "Other", "device": "desktop"}
    assert facets.session_env("", "", "not an object") == hostile


def test_the_facet_filter_is_exact_matches_on_the_stored_fields() -> None:
    assert facets.facet_filter(browser="Chrome", user=" u_1 ", page=None) == {
        "env.browser": "Chrome",
        "end_user.userId": "u_1",
    }
    assert facets.facet_filter() == {}
