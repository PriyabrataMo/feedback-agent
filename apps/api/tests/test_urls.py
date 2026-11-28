"""URL privacy mask: what we store and what reaches a ticket. Mirrors packages/sdk/src/nav.ts maskUrl."""

import pytest

from app.tickets.sanitize import clean_url
from app.urls import mask_url


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("https://app.example/a/b?token=abc&x=1#frag", "https://app.example/a/b"),
        ("https://user:pw@app.example:8443/a?x=1", "https://app.example:8443/a"),
        ("https://app.example/#/settings?tab=billing", "https://app.example/#/settings"),
        ("https://app.example/#!/a/b", "https://app.example/#!/a/b"),
        ("https://app.example/#section", "https://app.example/"),
        ("/relative/path?x=1#y", "/relative/path"),
        ("//evil.example/x?y=1", "/x"),
        ("http:///x", "/x"),
        ("javascript:alert(1)", ""),
        ("data:text/html,x", ""),
        ("ftp://host/x", ""),
        ("http://host/with space", ""),
        ("http://[::1/x", ""),
        ("", ""),
        (None, ""),
        (42, ""),
    ],
)
def test_mask_url(raw, masked):
    assert mask_url(raw) == masked


def test_mask_url_clips_to_max_len():
    assert mask_url("https://app.example/" + "a" * 5000, 100) == ("https://app.example/" + "a" * 80)


def test_clean_url_is_absolute_masked_and_markdown_safe():
    assert clean_url("https://app.example/a?token=1#x") == "https://app.example/a"
    assert clean_url("https://u:p@app.example/a") == "https://app.example/a"
    assert clean_url("https://app.example/a<b>") == "https://app.example/a%3Cb%3E"
    assert clean_url("/relative?x=1") == "" and clean_url("javascript:alert(1)") == ""
    assert (
        clean_url("https://app.example/" + "a" * 600, 100)
        == "https://app.example/" + "a" * 79 + "…"
    )
