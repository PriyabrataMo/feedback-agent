"""
Slack: a project's reports posted to a channel through an incoming webhook.

The webhook URL is the credential (whoever holds it can post to the channel), so it is sealed on the destination like a
webhook's signing secret and never read back. Only Slack's own hosts are accepted. That is also why the post goes out
through the provider client, as Linear's and GitHub's do (a test or a local stack can stand in for Slack), and not through
the vetted path a customer's own webhook URL takes: the host is never the customer's to choose.

A report is one Block Kit message inside one attachment, which gives the colour bar for its severity. Everything a person
said (the title, the summary, the page) reaches Slack as text that cannot make a link, a mention or markup: `&`, `<` and `>`
are escaped, which is all Slack's `mrkdwn` needs.
"""

import re
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import urlsplit

import httpx

from ..tenancy.errors import Invalid
from ..tickets import TicketError
from ..tickets.base import is_retryable_status, parse_retry_after
from ..tickets.sanitize import clean_line

HOSTS: Final = ("hooks.slack.com", "hooks.slack-gov.com")
URL_FORMAT: Final = "https://hooks.slack.com/services/your/webhook/path"
MIN_SEVERITIES: Final = ("any", "high")
EVENTS: Final = ("session.completed",)
TIMEOUT: Final = 10.0
_MAX_URL: Final = 512
_PATH = re.compile(r"^/(services|workflows|triggers)/[A-Za-z0-9/_-]{8,200}$")
_WORD = re.compile(r"^[a-z_]{2,40}$")

# severity -> (what it is called, the attachment's colour bar, Slack's emoji for it)
_LOOK: Final = {
    "critical": ("Critical", "#b42318", ":red_circle:"),
    "high": ("High", "#dc6803", ":large_orange_circle:"),
    "medium": ("Medium", "#ca8504", ":large_yellow_circle:"),
    "low": ("Low", "#667085", ":white_circle:"),
}
_UNRATED: Final = ("Unrated", "#667085", ":white_circle:")


class Skipped(Exception):
    """Not an error: this destination does not want this report (it is below the minimum severity)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def check_url(value: object) -> str:
    """The incoming-webhook URL, as it will be stored, or a 422 that says what a Slack one looks like."""
    refused = Invalid("invalid_slack_url", field="url", allowed={"format": URL_FORMAT})
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_URL:
        raise refused
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        raise refused from None
    if (
        parts.scheme != "https"
        or parts.hostname not in HOSTS
        or port is not None
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or not _PATH.fullmatch(parts.path)
    ):
        raise refused
    return f"https://{parts.hostname}{parts.path}"


def check_min_severity(value: object, default: str = "any") -> str:
    if value is None:
        return default
    if value not in MIN_SEVERITIES:
        raise Invalid("invalid_min_severity", field="minSeverity", allowed=list(MIN_SEVERITIES))
    return str(value)


def passes(minimum: object, severity: object) -> bool:
    """Whether a report of this severity is sent to a destination with this minimum."""
    return minimum != "high" or severity in ("high", "critical")


# --- the message ------------------------------------------------------------------------------------


def _text(value: object, limit: int) -> str:
    """One line of someone else's words as Slack text: it cannot become a link, a mention or a block."""
    flat = clean_line(value, limit)
    return flat.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _field(name: str, value: str) -> dict[str, str]:
    return {"type": "mrkdwn", "text": f"*{name}*\n{value}"}


def _button(label: str, url: str, action: str, *, primary: bool = False) -> dict[str, Any]:
    button: dict[str, Any] = {
        "type": "button",
        "text": {"type": "plain_text", "text": label},
        "url": url,
        "action_id": action,
    }
    if primary:
        button["style"] = "primary"
    return button


def report_message(
    *,
    title: str,
    severity: str,
    area: str,
    summary: str,
    expected: str,
    actual: str,
    page: str,
    reporter: str,
    project: str,
    url: str,
    ticket_url: str | None = None,
) -> dict[str, Any]:
    """A finished report as a Slack message: the title linked to the session, the facts, the first lines of the summary."""
    label, color, dot = _LOOK.get(severity, _UNRATED)
    link = url.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    name = _text(title, 150).replace("|", "/") or "Untitled report"
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": f"{dot} *<{link}|{name}>*"}}
    ]
    if summary := _text(summary, 400):
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": summary}})
    blocks.append(
        {
            "type": "section",
            "fields": [
                _field("Severity", label),
                _field("Area", _text(area, 60) or "Not rated"),
                _field("Project", _text(project, 80) or "Unknown"),
                _field("Page", _text(page, 80) or "Not captured"),
                _field("Reporter", _text(reporter, 80) or "Anonymous"),
            ],
        }
    )
    if expected or actual:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Expected* {_text(expected, 160) or 'not stated'}\n"
                    f"*Actual* {_text(actual, 160) or 'not stated'}",
                },
            }
        )
    buttons = [_button("Open in Showbug", url, "open_report", primary=True)]
    if ticket_url and ticket_url.startswith("https://"):
        buttons.append(_button("Open ticket", ticket_url, "open_ticket"))
    blocks.append({"type": "actions", "elements": buttons})
    return {
        "text": f"{label} report: {name}",
        "attachments": [{"color": color, "blocks": blocks}],
    }


def ping_message(project: str) -> dict[str, Any]:
    """What "Send test message" posts: proof the URL reaches the channel, and what will arrive there."""
    where = _text(project, 80) or "this project"
    return {
        "text": "Showbug is connected to this channel.",
        "blocks": [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": ":white_check_mark: *Showbug is connected to this channel.*\n"
                    f"New reports from {where} will be posted here.",
                },
            }
        ],
    }


# --- the post ---------------------------------------------------------------------------------------


def _reason(response: httpx.Response) -> str | None:
    """Slack's own one-word reason (`no_service`, `channel_is_archived`), when that is all the body says."""
    word = response.text.strip()[:60]
    return word if _WORD.fullmatch(word) else None


async def post(client: httpx.AsyncClient, url: str, message: Mapping[str, Any]) -> int:
    """Post once. Returns the status; raises TicketError (retryable or not) on a failure."""
    try:
        response = await client.post(url, json=message, timeout=TIMEOUT)
    except (httpx.HTTPError, TimeoutError) as exc:
        raise TicketError(f"slack request failed: {type(exc).__name__}", retryable=True) from None
    status = response.status_code
    if 200 <= status < 300:
        return status
    reason = _reason(response)
    raise TicketError(
        f"slack returned HTTP {status}" + (f" ({reason})" if reason else ""),
        retryable=is_retryable_status(status),
        retry_after=parse_retry_after(response),
        status=status,
    )
