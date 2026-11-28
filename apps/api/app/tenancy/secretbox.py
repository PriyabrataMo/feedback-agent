"""
Encryption for the secrets a tenant hands us (a ticket webhook's signing secret, a Linear key).

Write-only by design: the dashboard can set a secret and see that one exists, never read it back, and
the data layer hides `sink.secret_enc` from every read unless a caller names it (`reveal`). The only
code that decrypts is the worker, at the moment it delivers a ticket.

Each secret is sealed together with the context it belongs to, `org/project/purpose`. Opening it with
a different context fails, so a ciphertext copied from one project's row into another's (a bug, or an
attacker with write access to a row but not to the key) is useless rather than usable.

Keys are Fernet keys (AES-128-CBC + HMAC-SHA256). `SECRETS_KEY` seals new secrets; `SECRETS_KEY_PREVIOUS`
(comma-separated for several) only opens old ones, which is what makes rotation possible without
downtime: add the new key, `reseal` every row, drop the old key.
"""

import base64
import hashlib
import hmac
import json
from collections.abc import Sequence
from typing import Final, Self

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from ..config import Settings

PREFIX: Final = "v1:"
MAX_SECRET_BYTES: Final = 2048
MAX_SEALED_CHARS: Final = 4096  # what the `sink.secret_enc` validator on the row accepts


class SecretError(Exception):
    """
    Never carries a secret, a ciphertext or a key: `reason` is one of no_key, bad_key,
    secrets_key_required, empty, too_long, malformed, undecryptable, wrong_context.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SecretBox:
    def __init__(self, keys: Sequence[str]):
        if not keys:
            raise SecretError("no_key")
        try:
            fernets = [Fernet(key) for key in keys]
        except (ValueError, TypeError):
            raise SecretError("bad_key") from None
        self._primary = fernets[0]
        self._all = MultiFernet(fernets)

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """
        Production must have a key: refusing to start beats sealing secrets under a key that anyone
        who has read this file could derive. Development and tests derive a stable key from the dev
        storage secret, so a local database keeps opening across restarts.
        """
        if settings.secrets_key:
            previous = [k.strip() for k in (settings.secrets_key_previous or "").split(",")]
            return cls([settings.secrets_key, *[k for k in previous if k]])
        if settings.is_production:
            raise SecretError("secrets_key_required")
        seed = b"showbug/dev/secretbox/" + settings.dev_storage_secret.encode()
        return cls([base64.urlsafe_b64encode(hashlib.sha256(seed).digest()).decode()])

    def seal(self, secret: str, *, context: str) -> str:
        if not isinstance(secret, str) or not secret or not isinstance(context, str) or not context:
            raise SecretError("empty")
        try:
            size = len(secret.encode())
            payload = json.dumps(
                {"c": context, "s": secret}, ensure_ascii=False, separators=(",", ":")
            ).encode()
        except UnicodeEncodeError:  # a lone surrogate: not text anyone could have typed
            raise SecretError("malformed") from None
        if size > MAX_SECRET_BYTES:
            raise SecretError("too_long")
        sealed = PREFIX + self._primary.encrypt(payload).decode()
        if (
            len(sealed) > MAX_SEALED_CHARS
        ):  # JSON escapes (control characters) can outgrow the byte cap
            raise SecretError("too_long")
        return sealed

    def open(self, sealed: str, *, context: str) -> str:
        data = self._decrypt(sealed)
        try:
            plain = json.loads(data)
        except ValueError:
            raise SecretError("malformed") from None
        if (
            not isinstance(plain, dict)
            or not isinstance(plain.get("c"), str)
            or not isinstance(plain.get("s"), str)
        ):
            raise SecretError("malformed")
        if not isinstance(context, str) or not hmac.compare_digest(
            plain["c"].encode("utf-8", "surrogatepass"), context.encode("utf-8", "surrogatepass")
        ):
            raise SecretError("wrong_context")
        return plain["s"]

    def reseal(self, sealed: str) -> str:
        """The same secret and context, encrypted under the primary key."""
        token = self._token(sealed)
        try:
            return PREFIX + self._all.rotate(token).decode()
        except InvalidToken:
            raise SecretError("undecryptable") from None

    def needs_rotation(self, sealed: str) -> bool:
        """
        True when `sealed` opens only with an older key. A value no key opens is an error, not a
        yes: a rotation job should report it rather than quietly skip or retry it.
        """
        try:
            self._primary.decrypt(self._token(sealed))
        except InvalidToken:
            self._decrypt(sealed)  # raises SecretError("undecryptable") when no key opens it
            return True
        return False

    def _token(self, sealed: str) -> bytes:
        if not isinstance(sealed, str) or not sealed.startswith(PREFIX):
            raise SecretError("malformed")
        try:
            return sealed[len(PREFIX) :].encode("ascii")
        except UnicodeEncodeError:
            raise SecretError("malformed") from None

    def _decrypt(self, sealed: str) -> bytes:
        try:
            return self._all.decrypt(self._token(sealed))
        except InvalidToken:
            raise SecretError("undecryptable") from None
