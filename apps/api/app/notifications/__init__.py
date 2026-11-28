"""
What Showbug tells people without being asked: an email when a report is ready, when deliveries keep failing and when
someone is mentioned in a comment. Each event function writes its emails to the mail outbox (`email_jobs`, app/mail) and
never raises: a notification must not be able to break the report, the delivery or the comment that caused it. Each is
safe to call again for the same event: an email's `key` is unique, so a repeat adds nothing.

The functions below are the whole interface the rest of the API calls. Their bodies belong to the notifications work
(`.audit/insights-contract.md`, section "Notifications").
"""

from collections.abc import Mapping, Sequence
from typing import Any

from ..sessions import Session
from ..state import Services
from ..tenancy.dashboard_auth import Actor
from ..tenancy.scope import ProjectScope
from ..tickets import TicketDraft


async def report_ready(services: Services, row: Mapping[str, Any], draft: TicketDraft) -> None:
    """A session was summarised: email the members who asked for new reports, or for high-severity ones."""
    return None


async def delivery_failed(
    services: Services, doc: Mapping[str, Any], dest: Mapping[str, Any], message: str
) -> None:
    """A delivery ran out of tries (or had nowhere to go): email the admins who asked, once a day per destination."""
    return None


async def mention(
    services: Services,
    scope: ProjectScope,
    *,
    session: Session,
    comment: Mapping[str, Any],
    author: Actor,
    user_ids: Sequence[str],
) -> None:
    """A comment mentioned these members: email each who asked to hear about mentions (never the author)."""
    return None
