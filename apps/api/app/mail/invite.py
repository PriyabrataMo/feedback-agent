"""
The invitation email: plain text and simple HTML. Everything a person typed (a name, an organisation) is
flattened to one line and escaped, so it cannot add a header, a paragraph or markup. No images, no tracking
pixel: the only link is the accept link.
"""

from datetime import datetime
from html import escape

from .sender import Email

_HTML = """\
<!doctype html>
<html lang="en">
<body style="margin:0;padding:24px;background:#f4f5f7;font-family:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif;color:#14181f;">
<div style="max-width:520px;margin:0 auto;padding:28px;background:#ffffff;border-radius:8px;">
<p style="margin:0 0 16px;font-size:13px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#5b6472;">Showbug</p>
<h1 style="margin:0 0 12px;font-size:20px;line-height:1.3;">{who} invited you to join {team}</h1>
<p style="margin:0 0 20px;font-size:15px;line-height:1.5;">You were invited to {team} on Showbug with the <strong>{role}</strong> role.</p>
<p style="margin:0 0 20px;"><a href="{url}" style="display:inline-block;padding:12px 20px;background:#14181f;color:#ffffff;text-decoration:none;border-radius:6px;font-weight:600;">Accept invitation</a></p>
<p style="margin:0 0 8px;font-size:13px;line-height:1.5;color:#5b6472;">Or paste this link into your browser:<br><a href="{url}" style="color:#5b6472;word-break:break-all;">{url}</a></p>
<p style="margin:16px 0 0;font-size:13px;line-height:1.5;color:#5b6472;">This invitation is for {to} and expires on {until} (UTC). If you were not expecting it, you can ignore this email.</p>
</div>
</body>
</html>
"""


def link(base: str, token: str) -> str:
    return f"{base}/invite/{token}"


def one_line(value: str, limit: int = 80) -> str:
    """One printable line, so a name cannot start a new line of the email or of its subject."""
    printable = "".join(c for c in value if c.isprintable() or c.isspace())
    return " ".join(printable.split())[:limit]


def invite_email(
    *, to: str, inviter: str, org: str, role: str, url: str, expires_at: datetime
) -> Email:
    who, team = one_line(inviter), one_line(org)
    until = f"{expires_at.day} {expires_at:%B %Y}"
    text = (
        f"{who} invited you to join {team} on Showbug, with the {role} role.\n\n"
        f"Accept the invitation:\n{url}\n\n"
        f"This invitation is for {to} and expires on {until} (UTC).\n"
        "If you were not expecting it, you can ignore this email.\n"
    )
    html = _HTML.format(
        who=escape(who),
        team=escape(team),
        role=escape(role),
        to=escape(to),
        url=escape(url),
        until=escape(until),
    )
    return Email(to, f"{who} invited you to join {team} on Showbug", text, html)
