"""
0002: people sign in with Google, so a user no longer needs a password.

`password_hash` stays in the schema (and keeps its scrypt shape, so plaintext is still refused) but is
no longer required. A user gains the stable Google account id (`google_sub`) and a profile picture.
The `google_sub` index is unique among the users that have one, which is what makes "this Google
account is this user" a fact the database enforces instead of the sign-in code.
"""

from ..ddl import CreateCollection, CreateIndex
from ..migrate import Migration
from .m0001_init import COUNT, DATE, maybe, one_of, text, validator

STEPS = (
    CreateCollection(
        "users",
        validator(
            ["email", "email_lc", "status", "created_at"],
            {
                "email": text(max_len=254),
                "email_lc": text(max_len=254),
                "name": text(max_len=120),
                "password_hash": text(
                    max_len=512,
                    pattern=r"^scrypt\$[0-9]+\$[0-9]+\$[0-9]+\$[A-Za-z0-9_-]+\$[A-Za-z0-9_-]+$",
                ),
                "google_sub": text(max_len=64, pattern="^[0-9A-Za-z._-]+$"),
                "picture_url": text(max_len=2048, pattern="^https://"),
                "status": one_of("active", "disabled"),
                "failed_logins": COUNT,
                "locked_until": maybe(DATE),
                "last_login_at": maybe(DATE),
                "created_at": DATE,
                "updated_at": DATE,
            },
            {"$expr": {"$eq": ["$email_lc", {"$toLower": "$email"}]}},
        ),
    ),
    CreateIndex(
        "users",
        "google_sub_unique",
        (("google_sub", 1),),
        unique=True,
        partial={"google_sub": {"$type": "string"}},
    ),
)

MIGRATION = Migration("0002", "google_identity", STEPS)
