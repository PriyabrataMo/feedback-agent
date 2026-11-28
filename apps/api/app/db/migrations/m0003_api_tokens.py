"""
0003: the machine API. `api_tokens` (an org's `sbp_` tokens: only the SHA-256 of a secret is stored, with the
scopes it was issued for) and `idempotency_keys` (a create's recorded outcome, kept 24 hours so a retry with the
same `Idempotency-Key` gets the same answer instead of a second resource).
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import DATE, ID, one_of, text, validator

_SHA256_HEX = "^[a-f0-9]{64}$"
_SCOPE = r"^[a-z]+:(read|write)$"

STEPS = (
    CreateCollection(
        "api_tokens",
        validator(
            [
                "org_id",
                "user_id",
                "name",
                "token_hash",
                "hint",
                "scopes",
                "status",
                "created_at",
                "expires_at",
            ],
            {
                "org_id": ID,
                "user_id": ID,
                "name": text(max_len=80),
                "token_hash": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                "hint": text(max_len=8),
                "scopes": {
                    "bsonType": "array",
                    "minItems": 1,
                    "maxItems": 24,
                    "items": text(max_len=40, pattern=_SCOPE),
                },
                "status": one_of("active", "revoked"),
                "created_at": DATE,
                "expires_at": DATE,
                "last_used_at": DATE,
                "revoked_at": DATE,
                "revoked_by": ID,
            },
        ),
    ),
    CreateIndex("api_tokens", "token_hash_unique", (("token_hash", 1),), unique=True),
    CreateIndex("api_tokens", "org_created", (("org_id", 1), ("created_at", -1))),
    CreateIndex("api_tokens", "org_user", (("org_id", 1), ("user_id", 1), ("status", 1))),
    CreateCollection(
        "idempotency_keys",
        validator(
            ["org_id", "fingerprint", "status", "created_at", "expires_at"],
            {
                "org_id": ID,
                "fingerprint": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                "status": one_of("pending", "complete"),
                "body": {"bsonType": "string"},
                "created_at": DATE,
                "expires_at": DATE,
            },
        ),
    ),
    CreateIndex("idempotency_keys", "expires_ttl", (("expires_at", 1),), expire_after_seconds=0),
)

MIGRATION = Migration("0003", "api_tokens", STEPS)
