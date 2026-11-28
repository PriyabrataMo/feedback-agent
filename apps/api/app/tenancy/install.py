"""
The code that puts the widget on a customer's page, for the CLI, the MCP server and the API.

The dashboard shows the same three snippets (apps/web/src/lib/snippets.ts, and tests/test_install.py holds the two
together), so a person who copies one from the project page and an agent that asks for it get the same text. The
answer also carries the parts (`loaderUrl`, `apiUrl`, `publicKey`), so a tool that edits a file can write them
itself instead of cutting them out of the text.
"""

from typing import Any, Final, Literal

from ..public_urls import PublicUrls
from ..state import Services
from . import projects
from .dashboard_auth import OrgAccess
from .errors import Conflict, NotFound

type Framework = Literal["html", "next-app", "react"]
FRAMEWORKS: Final[tuple[Framework, ...]] = ("html", "next-app", "react")
_KEY_OF: Final = {"html": "html", "next-app": "nextjs", "react": "react"}


def snippets(loader: str, api: str, key: str) -> dict[str, str]:
    return {
        "html": f"""<script
  src="{loader}"
  data-key="{key}"
  data-api="{api}"
  async
></script>""",
        "nextjs": f"""// app/layout.tsx
import Script from "next/script";

export default function RootLayout({{ children }}: {{ children: React.ReactNode }}) {{
  return (
    <html lang="en">
      <body>
        {{children}}
        <Script
          src="{loader}"
          data-key="{key}"
          data-api="{api}"
          strategy="afterInteractive"
        />
      </body>
    </html>
  );
}}""",
        "react": f"""// showbug.tsx — render <Showbug /> once, near the root of your app.
import {{ useEffect }} from "react";

type ShowbugUser = {{ userId?: string; accountId?: string; plan?: string }};

export function Showbug({{ user }}: {{ user?: ShowbugUser }}) {{
  useEffect(() => {{
    if (document.querySelector("script[data-showbug]")) return;
    const script = document.createElement("script");
    script.src = "{loader}";
    script.async = true;
    script.dataset.showbug = "";
    script.dataset.key = "{key}";
    script.dataset.api = "{api}";
    document.body.appendChild(script);
  }}, []);

  useEffect(() => {{
    // Runs without a user too, so a sign-out clears the one the widget remembers.
    const identify = () => (window as any).Showbug?.identify(user ?? {{}});
    identify();
    const script = document.querySelector("script[data-showbug]");
    script?.addEventListener("load", identify);
    return () => script?.removeEventListener("load", identify);
  }}, [user?.userId, user?.accountId, user?.plan]);

  return null;
}}""",
    }


async def install_view(
    services: Services,
    access: OrgAccess,
    project_id: object,
    urls: PublicUrls,
    framework: Framework,
    key_id: str | None,
) -> dict[str, Any]:
    """The snippets with one of the project's active keys in them: `key_id`, else the oldest."""
    project = await projects.get_project(services, access, project_id)
    active = [key for key in project["keys"] if key["status"] == "active"]
    if key_id is None:
        if not active:
            raise Conflict("no_active_key")
        key = active[0]
    else:
        key = next((k for k in active if k["id"] == key_id), None)
        if key is None:
            raise NotFound()  # unknown, or revoked: a revoked key is never put on a page
    code = snippets(urls.loader, urls.api, key["publicKey"])
    return {
        "projectId": project["id"],
        "projectName": project["name"],
        "framework": framework,
        "snippet": code[_KEY_OF[framework]],
        **code,
        "loaderUrl": urls.loader,
        "apiUrl": urls.api,
        "publicKey": key["publicKey"],
        "keyId": key["id"],
        "allowedOrigins": project["allowedOrigins"],
        "docsUrl": f"{urls.docs}/install",
    }
