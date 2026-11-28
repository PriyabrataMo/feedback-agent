"""
0010: the browser sign-in for machines (the CLI's device-code login, app/tenancy/device_login.py). `device_codes`
holds one request: what a terminal asked for (a name and scopes), the person's answer, and, between that answer and
the terminal collecting it, the new API token sealed under the server's key. The row is keyed by the SHA-256 of the
long device code only the terminal knows; the short code a person types is stored only as a hash too.

A request lives ten minutes and the row goes an hour after that (a TTL index), so a code nobody used leaves nothing
behind. Expand only, so the build that is still running keeps working: it adds a collection that build never names.
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import DATE, ID, one_of, text, validator

_SEALED = text(max_len=8192, pattern=r"^v[0-9]+:")
_SHA256_HEX = "^[a-f0-9]{64}$"
_SCOPE = r"^[a-z]+:(read|write)$"
# A row outlives its code by this long, so a late poll still hears "expired" instead of "unknown".
KEEP_AFTER_EXPIRY_SECONDS = 3600

STEPS = (
    CreateCollection(
        "device_codes",
        validator(
            [
                "user_code_hash",
                "status",
                "scopes",
                "expires_in_days",
                "interval",
                "created_at",
                "expires_at",
            ],
            {
                "user_code_hash": text(max_len=64, min_len=64, pattern=_SHA256_HEX),
                "status": one_of("pending", "approved", "denied", "consumed"),
                "client_name": text(max_len=60),
                "scopes": {
                    "bsonType": "array",
                    "minItems": 1,
                    "maxItems": 24,
                    "items": text(max_len=40, pattern=_SCOPE),
                },
                # What the terminal asked the token's life to be; the token is made when a person approves.
                "expires_in_days": {"bsonType": ["int", "long"], "minimum": 1, "maximum": 365},
                # Seconds the terminal must leave between polls; it grows when the terminal polls too fast.
                "interval": {"bsonType": ["int", "long"], "minimum": 1, "maximum": 120},
                "last_polled_at": DATE,
                # The answer: who gave it, for which organisation, and the token that was made.
                "user_id": ID,
                "granted_org": ID,
                "token_id": ID,
                "token_name": text(max_len=80),
                "token_expires_at": DATE,
                # Fernet token (app/tenancy/secretbox.py): present only from approval until the terminal collects it.
                "token_enc": _SEALED,
                "created_at": DATE,
                "expires_at": DATE,
                "approved_at": DATE,
                "denied_at": DATE,
                "consumed_at": DATE,
            },
        ),
    ),
    CreateIndex("device_codes", "user_code_hash_unique", (("user_code_hash", 1),), unique=True),
    CreateIndex(
        "device_codes",
        "expires_ttl",
        (("expires_at", 1),),
        expire_after_seconds=KEEP_AFTER_EXPIRY_SECONDS,
    ),
)

MIGRATION = Migration("0010", "device_codes", STEPS)
