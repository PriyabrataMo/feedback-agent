"""
`error.code` is the contract and `error.message` is its sentence (app/error_messages.py). A code the
application can raise with no sentence would answer with a generic one for its status, which is true but
unhelpful to the agent reading it, so this reads the source and fails when a raised code has no entry (and when
an entry has outlived its code). It reads the syntax tree rather than text, so a code in a conditional or
passed as `code=` is found too.
"""

import ast
import re
from pathlib import Path
from typing import Final

from app.api_errors import _FRAMEWORK_CODES
from app.error_messages import MESSAGES, message_for

APP: Final = Path(__file__).resolve().parent.parent / "app"
RAISED_BY: Final = {
    "Invalid",
    "Conflict",
    "Forbidden",
    "NotFound",
    "Unauthenticated",
    "RateLimited",
    "DomainError",
}
# The defaults of the error classes (app/tenancy/errors.py) are raised without naming a code.
DEFAULTS: Final = {
    "bad_request",
    "unauthenticated",
    "forbidden",
    "not_found",
    "conflict",
    "invalid",
}
# Raised from places a caller of the management API cannot reach (the operator CLI), so a status sentence will do.
OPERATOR_ONLY: Final = {"password_invalid", "password_too_short", "password_too_long"}
# Raised below the widget's data plane, which answers the flat `{"error": code}` with no sentence.
DATA_PLANE_ONLY: Final = {"bad_seq"}
# Answered by the error handlers themselves, not raised by a route.
HANDLER_CODES: Final = {"bad_json", "unavailable", "internal"} | set(_FRAMEWORK_CODES.values())


def _strings(node: ast.AST | None) -> set[str]:
    """Every plain string in an expression (`"a" if x else "b"` has two); an f-string has none."""
    if node is None or isinstance(node, ast.JoinedStr):
        return set()
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    found: set[str] = set()
    for child in ast.iter_child_nodes(node):
        found |= _strings(child)
    return found


def _callee(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def raised_codes() -> set[str]:
    codes = set(DEFAULTS)
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.FunctionDef):  # `check_name(..., code="invalid_name")` defaults
                positional = node.args.args[len(node.args.args) - len(node.args.defaults) :]
                pairs = [
                    *zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True),
                    *zip(positional, node.args.defaults, strict=True),
                ]
                for param, default in pairs:
                    if param.arg == "code":
                        codes |= _strings(default)
            if not isinstance(node, ast.Call):
                continue
            name = _callee(node.func)
            if name in RAISED_BY and node.args:
                codes |= _strings(node.args[0])
            if name in ("_text", "required_text", "credential_text") and len(node.args) >= 3:
                codes |= _strings(node.args[2])
            if (
                name == "UnsafeUrl" and node.args
            ):  # becomes `webhook_<reason>` in integrations/manage.py
                codes |= {f"webhook_{reason}" for reason in _strings(node.args[0])}
            for keyword in node.keywords:
                if keyword.arg == "code":
                    codes |= _strings(keyword.value)
    return codes


def test_the_scan_finds_the_codes_it_should():
    codes = raised_codes()
    assert {"invalid_name", "invalid_label", "provider_refused", "webhook_https_required"} <= codes
    assert {"slug_taken", "owner_required", "org_suspended", "token_limit"} <= codes
    assert {"insufficient_scope", "session_required", "idempotency_key_reused"} <= codes
    assert {"invalid_cursor", "invalid_scopes", "invalid_expiry"} <= codes
    assert {"invalid_api_key", "invalid_token"} <= codes  # credential_text(value, max_len, code)


def test_every_code_the_application_raises_has_its_own_sentence():
    missing = raised_codes() - set(MESSAGES) - OPERATOR_ONLY - DATA_PLANE_ONLY
    assert not missing, f"add a sentence to app/error_messages.py for: {sorted(missing)}"


def test_no_sentence_outlives_its_code():
    unused = set(MESSAGES) - raised_codes() - HANDLER_CODES
    assert not unused, f"nothing raises these any more: {sorted(unused)}"


def test_codes_are_snake_case_and_sentences_are_sentences():
    for code, sentence in MESSAGES.items():
        assert re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*", code), code
        assert sentence[0].isupper(), code
        assert sentence.rstrip().endswith((".", "-")), (code, sentence)
        assert "{" not in sentence and "}" not in sentence and "%" not in sentence, code
        assert len(sentence) <= 200, code
        assert sentence == sentence.strip() and "  " not in sentence, code


def test_a_status_sentence_covers_a_code_nobody_wrote_one_for():
    for status in (400, 401, 403, 404, 405, 409, 413, 415, 422, 429, 503):
        assert message_for("brand_new_code", status)
    assert message_for("brand_new_code", 500) == MESSAGES["internal"]
