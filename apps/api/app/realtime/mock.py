import time

from . import ClientSession, RealtimeCall


class MockProvider:
    """
    Used when no provider key is configured. The browser side greets with speechSynthesis and ends on
    the Done button, which lets capture, upload and ticket plumbing be tested end to end without a key.
    """

    name = "mock"

    async def create_client_session(
        self, *, instructions: str, session_id: str = ""
    ) -> ClientSession:
        return ClientSession(
            provider="mock",
            model="mock",
            client_secret="",
            expires_at=int(time.time()) + 300,
            connect_url="",
            instructions=instructions,
        )

    async def connect(self, *, instructions: str, offer_sdp: str) -> RealtimeCall:
        raise RuntimeError("the mock provider has no calls")

    async def hang_up(self, call_id: str) -> None:
        return None
