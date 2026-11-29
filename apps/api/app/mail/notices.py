"""
The notification emails (app/notifications): a new report, an integration that stopped delivering, a mention. Like the
invitation, plain text and simple HTML, every value someone typed flattened to one line and escaped, and one link.
"""

from collections.abc import Mapping
from html import escape
from typing import Any

from .invite import one_line
from .sender import Email

_HTML = """\
<!doctype html>
<html lang="en">
<body style="margin:0;padding:24px;background:#f4f5f7;font-family:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif;color:#14181f;">
<div style="max-width:520px;margin:0 auto;padding:28px;background:#ffffff;border-radius:8px;">
<p style="margin:0 0 16px;font-size:13px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#5b6472;">Showbug · {org}</p>
<h1 style="margin:0 0 12px;font-size:20px;line-height:1.3;">{heading}</h1>
{body}
<p style="margin:20px 0 0;"><a href="{url}" style="display:inline-block;padding:12px 20px;background:#14181f;color:#ffffff;text-decoration:none;border-radius:6px;font-weight:600;">{action}</a></p>
<p style="margin:20px 0 0;font-size:13px;line-height:1.5;color:#5b6472;">You get this email because of your notification settings in {org}. Change them under Settings, Notifications.</p>
</div>
</body>
</html>
"""


def _para(text: str) -> str:
    return f'<p style="margin:0 0 12px;font-size:15px;line-height:1.5;">{escape(text)}</p>'


def _email(
    to: str, org: str, subject: str, heading: str, lines: list[str], action: str, url: str
) -> Email:
    text = "\n\n".join([heading, *lines, f"{action}:\n{url}"]) + (
        f"\n\nYou get this email because of your notification settings in {org}.\n"
    )
    html = _HTML.format(
        org=escape(org),
        heading=escape(heading),
        body="".join(_para(line) for line in lines),
        url=escape(url),
        action=escape(action),
    )
    return Email(to, subject, text, html)


def render(kind: str, to: str, data: Mapping[str, Any]) -> Email:
    """The email for one notification job. `data` was written by app/notifications when the job was queued."""
    org, url = one_line(str(data.get("org") or "Showbug")), str(data["url"])
    project = one_line(str(data.get("project") or "a project"))
    if kind == "report":
        title = one_line(str(data.get("title") or "Untitled report"), 150)
        severity = one_line(str(data.get("severity") or "unrated")).capitalize()
        lines = [f"{severity} severity, reported on {project}."]
        if page := one_line(str(data.get("page") or ""), 200):
            lines.append(f"Page: {page}")
        if summary := one_line(str(data.get("summary") or ""), 400):
            lines.append(summary)
        return _email(to, org, f"[{severity}] {title}", title, lines, "Open the report", url)
    if kind == "delivery_failed":
        where = one_line(str(data.get("kind") or "integration")).capitalize()
        error = one_line(str(data.get("error") or "no reason given"), 200)
        heading = f"{where} stopped receiving reports from {project}"
        lines = [f"The last delivery failed for good: {error}", "Fix it, then retry the delivery."]
        return _email(to, org, heading, heading, lines, "Open the integration", url)
    author = one_line(str(data.get("author") or "Someone"))
    heading = f"{author} mentioned you on a report"
    lines = [f"“{one_line(str(data.get('body') or ''), 300)}”"]
    if title := one_line(str(data.get("title") or ""), 150):
        lines.insert(0, f"On {title}:")
    return _email(to, org, heading, heading, lines, "Open the comment", url)
