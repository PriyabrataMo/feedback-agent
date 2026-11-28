from app.privacy import luhn, redact_card_numbers


def test_luhn():
    assert luhn("4242424242424242")
    assert luhn("378282246310005")
    assert not luhn("4242424242424241")


def test_redacts_cards():
    assert redact_card_numbers("my card is 4242 4242 4242 4242") == "my card is [REDACTED]"
    assert redact_card_numbers("5555-5555-5555-4444") == "[REDACTED]"
    assert redact_card_numbers("4242 4242 4242 4242 123") == "[REDACTED]"


def test_keeps_non_cards():
    for text in ("4242 4242 4242 4241", "at 1732800000000", "order 12345", "4" * 25):
        assert redact_card_numbers(text) == text
