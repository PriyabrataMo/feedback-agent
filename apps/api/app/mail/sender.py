"""
Outbound email behind one small interface, so nothing else knows which provider sends it.

  SesSender  AWS SES (sesv2 SendEmail). There are no keys in config: boto3's default chain finds the
             instance role, exactly as it does for S3.
  LogSender  development and tests: writes the message to the log. In production it refuses, so a
             deployment that forgot EMAIL_PROVIDER=ses fails loudly instead of dropping mail or
             printing invite links into its logs.

`send` returns the provider's message id, or raises EmailError, which says whether trying again can help.
"""

import asyncio
import logging
import secrets
from dataclasses import dataclass
from typing import Any, Final, Protocol

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from .. import aws
from ..config import Settings

log = logging.getLogger("showbug.mail")

# SES answers these when a later try can work. Anything else (a rejected message, an identity that is not
# verified yet, a missing permission) fails the same way every time.
_RETRYABLE: Final = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "LimitExceededException",
        "RequestTimeout",
        "InternalFailure",
        "ServiceUnavailable",
    }
)


@dataclass(frozen=True, slots=True)
class Email:
    to: str
    subject: str
    text: str
    html: str


class EmailError(Exception):
    """`reason` is short and safe to store: a provider's own message can carry account ids and ARNs."""

    def __init__(self, reason: str, *, retryable: bool):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


class EmailSender(Protocol):
    async def send(self, email: Email) -> str: ...


def _classify(exc: ClientError | BotoCoreError) -> EmailError:
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "Unknown"))[:60]
        status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))
        return EmailError(f"SES {code}", retryable=code in _RETRYABLE or status >= 500)
    return EmailError(f"SES unreachable ({type(exc).__name__})", retryable=True)


class SesSender:
    def __init__(
        self, sender: str, *, region: str, reply_to: str | None = None, client: Any = None
    ) -> None:
        self._from, self._region, self._reply_to = sender, region, reply_to
        # Built on first use, in the worker thread: boto3 reads its service models from disk.
        self._client = client

    def _send(self, email: Email) -> str:
        if self._client is None:
            self._client = aws.client(
                "sesv2",
                region_name=self._region,
                config=Config(
                    connect_timeout=5,
                    read_timeout=15,
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            )
        utf8 = lambda value: {"Data": value, "Charset": "UTF-8"}  # noqa: E731
        extra = {"ReplyToAddresses": [self._reply_to]} if self._reply_to else {}
        answer = self._client.send_email(
            FromEmailAddress=self._from,
            Destination={"ToAddresses": [email.to]},
            Content={
                "Simple": {
                    "Subject": utf8(email.subject),
                    "Body": {"Text": utf8(email.text), "Html": utf8(email.html)},
                }
            },
            **extra,
        )
        return str(answer["MessageId"])

    async def send(self, email: Email) -> str:
        try:
            return await asyncio.to_thread(self._send, email)
        except (ClientError, BotoCoreError) as exc:
            raise _classify(exc) from exc


class LogSender:
    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled

    async def send(self, email: Email) -> str:
        if not self._enabled:
            raise EmailError("email is not configured: set EMAIL_PROVIDER=ses", retryable=False)
        # A warning so it shows in a dev server's default output: this is the dev outbox.
        log.warning(
            "email (log provider) to=%s subject=%r\n%s", email.to, email.subject, email.text
        )
        return f"log-{secrets.token_hex(4)}"


def build_sender(settings: Settings) -> EmailSender:
    if settings.email_provider == "ses":
        return SesSender(
            settings.email_from, region=settings.ses_region, reply_to=settings.email_reply_to
        )
    return LogSender(enabled=not settings.is_production)
