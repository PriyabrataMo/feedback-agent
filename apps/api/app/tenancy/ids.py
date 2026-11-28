"""
Identifiers. Every id is `<prefix>_<16 hex>`: random, so one cannot be guessed from another, and
short enough to sit in a URL or an object-storage key. The shape is the data layer's ID_PATTERN
(no slash, dot, dollar or space), which is what makes an id safe as a storage path segment.
"""

import re
import secrets
from typing import Final, Literal, TypeGuard

from ..db import ID_RE

type Prefix = Literal[
    "org",
    "prj",
    "usr",
    "ses",
    "mem",
    "inv",
    "key",
    "aud",
    "dst",
    "con",
    "dlv",
    "evt",
    "tok",
    "eml",
    "job",
    "shr",
    "viw",
    "cmt",
]

_SLUG_MAX: Final = 40
_SLUG_MIN: Final = 3


def new_id(prefix: Prefix) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def is_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and ID_RE.fullmatch(value) is not None


def slugify(name: str, *, fallback: str = "org") -> str:
    """
    A lowercase, hyphenated slug that satisfies the validator's slug pattern
    (3-40 chars, `[a-z0-9-]`, no leading or trailing hyphen). Never empty. Uniqueness is the caller's
    job: it appends a random suffix when the unique index says the slug is taken.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:_SLUG_MAX].strip("-")
    if len(slug) < _SLUG_MIN:
        slug = f"{slug}-{fallback}".strip("-")[:_SLUG_MAX].strip("-")
    return slug.ljust(_SLUG_MIN, "x")


def with_suffix(slug: str) -> str:
    """The same slug made distinct: used when a unique index reports a collision."""
    suffix = secrets.token_hex(2)
    return f"{slug[: _SLUG_MAX - len(suffix) - 1].rstrip('-')}-{suffix}"
