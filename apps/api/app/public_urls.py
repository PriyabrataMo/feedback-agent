"""
Where Showbug lives, written the way a customer's page or an agent must use it: the loader script and the API
origin of the install snippet, the dashboard and the docs. The web origin is `DASHBOARD_BASE_URL`. The API origin is
`PUBLIC_API_URL` when it is set, else the origin the request arrived on (behind the proxy, the public host).
"""

from dataclasses import dataclass

from fastapi import Request

from .config import Settings


@dataclass(frozen=True, slots=True)
class PublicUrls:
    api: str
    web: str

    @property
    def loader(self) -> str:
        return f"{self.web}/sdk/loader.js"

    @property
    def docs(self) -> str:
        return f"{self.web}/docs"

    def as_dict(self) -> dict[str, str]:
        return {
            "apiUrl": self.api,
            "loaderUrl": self.loader,
            "dashboardUrl": self.web,
            "docsUrl": self.docs,
        }


def public_urls(settings: Settings, request: Request) -> PublicUrls:
    web = settings.dashboard_base_url.rstrip("/")
    return PublicUrls(settings.public_api_url or str(request.base_url).rstrip("/"), web)
