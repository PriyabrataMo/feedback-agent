"""The one client that reaches Linear and GitHub. Development and tests can point their hosts at fakes (PROVIDER_URLS)."""

import httpx

from ..config import Settings


class _Redirect(httpx.AsyncBaseTransport):
    """Sends a request for one of `hosts` to another address (scheme, host and port); everything else goes as it is."""

    def __init__(self, hosts: dict[str, str]):
        self._hosts = {host: httpx.URL(url) for host, url in hosts.items()}
        self._real = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if (target := self._hosts.get(request.url.host)) is not None:
            request.url = request.url.copy_with(
                scheme=target.scheme, host=target.host, port=target.port
            )
        return await self._real.handle_async_request(request)

    async def aclose(self) -> None:
        await self._real.aclose()


def provider_client(settings: Settings) -> httpx.AsyncClient:
    """Production never redirects: `Settings` leaves `provider_urls` empty there."""
    transport = _Redirect(settings.provider_urls) if settings.provider_urls else None
    return httpx.AsyncClient(timeout=20, transport=transport)
