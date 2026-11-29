"""Card numbers out of stored text: the server half of the SDK's redactCardNumbers (packages/sdk/src/privacy.ts)."""

import re

# Card numbers start with 2-6, so millisecond timestamps never match.
_CARD_RUN = re.compile(r"(?<!\d)[2-6](?:[ -]?\d){12,18}(?!\d)")
_SEP = re.compile(r"[ -]")


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def _is_card(run: str) -> bool:
    digits = _SEP.sub("", run)
    if luhn(digits):
        return True
    # A card number followed by a CVC or expiry after a separator.
    length = 0
    for group in _SEP.split(run):
        length += len(group)
        if 13 <= length < len(digits) and luhn(digits[:length]):
            return True
    return False


def redact_card_numbers(text: str) -> str:
    """Replaces Luhn-valid 13-19 digit runs (spaces or dashes allowed) with [REDACTED]."""
    return _CARD_RUN.sub(lambda m: "[REDACTED]" if _is_card(m.group()) else m.group(), text)


# The most characters a card number can take: 19 digits with a separator between each two.
_LONGEST_CARD = 19 + 18


def redact_then_cut(text: str, max_len: int) -> str:
    """
    `text` cut to `max_len` characters with no card number in it. Redacting first means a cut can never leave
    the start of a card number behind (cut first, and its first twelve digits are no card number any more).
    Only what could reach the cut is redacted, so the work stays bounded however long the text is.
    """
    return redact_card_numbers(text[: max_len + _LONGEST_CARD])[:max_len]
