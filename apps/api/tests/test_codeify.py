"""Linear links any `word.word`: the identifiers in a report are put in backticks before they are sent."""

import pytest

from app.tickets.linear import codeify


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("TypeError: cart.total is undefined", "TypeError: `cart.total` is undefined"),
        ("Opened index.md and node.js.", "Opened `index.md` and `node.js`."),
        ("window.location.href changed", "`window.location.href` changed"),
    ],
)
def test_dotted_names_become_code(text: str, expected: str) -> None:
    assert codeify(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Page: https://shop.example/cart.html?x=a.b",
        "Mail dana@shop.example about it",
        "Open src/app.tsx and ./lib/util.ts",
        "e.g. the pay button, i.e. nothing happens",
        "Version v1.2.3 and 1.5 seconds",
        "Already `cart.total` in code",
        "```text\n[error] cart.total is undefined\n```",
        "````text\nfence ``` inside cart.total\n````",
        "<!-- showbug-delivery:dlv_1.a --> and <a href='x.y'>x</a>",
    ],
)
def test_everything_else_is_left_alone(text: str) -> None:
    assert codeify(text) == text


def test_the_body_of_a_report_keeps_its_structure() -> None:
    body = (
        "## Summary\nThe page threw cart.total errors.\n\n- Page: https://shop.example/pay\n"
        "- Session: `ses_1` (2026-11-29T10:00:00.123Z to 2026-11-29T10:01:00.456Z)\n\n"
        "```text\n[user] cart.total broke\n```\n"
    )
    assert codeify(body) == body.replace("threw cart.total", "threw `cart.total`")
