"""
Everything that came from the end user's browser (transcript, console text, URLs, click labels) is
untrusted data. These helpers make it safe to embed in a ticket and in an LLM prompt:
strip control and invisible/bidi characters, truncate, and render multi-line text only inside a code
fence so it can never become headings, links, images or instructions in the tracker.
"""

import re

from ..urls import mask_url

# C0/C1 controls except \t and \n.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# Zero-width, bidi override/isolate ("Trojan source") and BOM characters.
_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿]")
# Half of a UTF-16 surrogate pair: JSON can escape one on its own ("\ud83d") and json.loads keeps it, but no
# UTF-8 can encode it, so text that holds one can be neither stored nor sent. It becomes U+FFFD, as in a body.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
_BACKTICKS = re.compile(r"`+")
# What a tracker makes live in prose: @mentions (people, teams), issue references, links, and bare domains (Linear
# links those). The tail keeps a token that follows one of these in the same code span, where it cannot start a new one.
_LIVE = re.compile(
    r"(?<![A-Za-z0-9])(?:@[\w-]+|(?:[\w.-]+/[\w.-]+)?#\d+|(?i:gh)-\d+)[\w@#/.-]*"
    r"|(?i:(?:https?|ftp)://|www\.|(?<![A-Za-z0-9/])//)(?:[^\s`<>]*[^\s`<>.,;:!?)\]'\"])?"
    r"|(?<![^\W_])(?:[\w-]+\.)+[A-Za-z]{2,}[\w@#/.-]*"
)


def clean_block(value: object, max_len: int) -> str:
    """Multi-line text: normalise newlines, drop control/invisible chars, mend lone surrogates, truncate."""
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE.sub("", _CONTROL.sub("", _LONE_SURROGATE.sub("\ufffd", text))).strip()
    return text if len(text) <= max_len else text[: max(max_len - 1, 0)].rstrip() + "…"


def clean_line(value: object, max_len: int) -> str:
    """Single-line text: like clean_block, with all whitespace runs collapsed."""
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    text = _INVISIBLE.sub("", _CONTROL.sub(" ", _LONE_SURROGATE.sub("\ufffd", text)))
    text = " ".join(text.split())
    return text if len(text) <= max_len else text[: max(max_len - 1, 0)].rstrip() + "…"


def clean_url(value: object, max_len: int = 500) -> str:
    """Absolute http(s) URL, privacy-masked (see mask_url: no query, no credentials). Anything else becomes ''."""
    masked = mask_url(clean_line(value, 2048))
    if not masked.startswith(("http://", "https://")):
        return ""
    # Percent-encode characters that could break out of markdown/HTML when the URL is printed bare.
    safe = "".join(f"%{ord(c):02X}" if c in '<>"`[]{}|^\\' else c for c in masked)
    return clean_line(safe, max_len)


def defang_markdown(value: object, max_len: int) -> str:
    """
    Single-line free text (e.g. LLM output derived from untrusted input) rendered as plain prose:
    brackets, angle brackets, backticks and `&` are escaped so it can't form links, images, HTML, entities or
    code, and mentions, issue references and bare links are put in code so they notify and link nobody.
    """
    text = clean_line(value, max_len)
    out, last = [], 0
    for found in _LIVE.finditer(text):
        out += [_escape(text[last : found.start()]), f"`{found.group()}`"]
        last = found.end()
    return "".join(out) + _escape(text[last:])


def _escape(text: str) -> str:
    for ch in ("\\", "`", "[", "]", "<", ">", "&"):
        text = text.replace(ch, "\\" + ch)
    return text


def fenced(value: object, max_len: int, info: str = "text") -> str:
    """Untrusted multi-line text inside a code fence longer than any backtick run it contains."""
    text = clean_block(value, max_len)
    longest = max((len(m) for m in _BACKTICKS.findall(text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{info}\n{text}\n{fence}"
