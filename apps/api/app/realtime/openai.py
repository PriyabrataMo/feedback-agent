import json
import re

import httpx

from . import ClientSession, RealtimeCall

API = "https://api.openai.com/v1/realtime"
# What a call id looks like (`rtc_...`); anything else is never put in a URL.
_CALL_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, voice: str, client: httpx.AsyncClient):
        self._api_key, self._model, self._voice, self._client = api_key, model, voice, client

    async def create_client_session(self, *, instructions: str, session_id: str) -> ClientSession:
        # Nothing is asked of the provider yet: the browser's offer goes to the relay, which opens the call.
        return ClientSession(
            provider="openai",
            model=self._model,
            client_secret="",
            expires_at=0,
            connect_url=f"/api/v1/sessions/{session_id}/realtime",
            instructions=instructions,
        )

    async def connect(self, *, instructions: str, offer_sdp: str) -> RealtimeCall:
        # The provider's server-side way to open a WebRTC call: the offer and the session's settings in one
        # multipart request made with the API key. The call then belongs to this key's project, so this key
        # can hang it up, and no credential is minted for the browser (a client secret can start several
        # calls until it expires).
        res = await self._client.post(
            f"{API}/calls",
            headers={"Authorization": f"Bearer {self._api_key}"},
            files={
                "sdp": (None, offer_sdp),
                "session": (None, json.dumps(self._session(instructions))),
            },
        )
        if res.status_code >= 400:
            # For the log (the route answers with a fixed error and never repeats this): a refusal says why.
            raise RuntimeError(f"OpenAI realtime call failed: {res.status_code} {res.text[:300]}")
        call_id = res.headers.get("location", "").rsplit("/", 1)[-1]
        return RealtimeCall(res.text, call_id if _CALL_ID.fullmatch(call_id) else None)

    async def hang_up(self, call_id: str) -> None:
        if not _CALL_ID.fullmatch(call_id):
            raise ValueError("not a call id")
        res = await self._client.post(
            f"{API}/calls/{call_id}/hangup", headers={"Authorization": f"Bearer {self._api_key}"}
        )
        if res.status_code >= 400 and res.status_code != 404:  # 404: it already ended
            raise RuntimeError(f"OpenAI realtime hangup failed: {res.status_code} {res.text[:300]}")

    def _session(self, instructions: str) -> dict:
        return {
            "type": "realtime",
            "model": self._model,
            "instructions": instructions,
            "audio": {
                "input": {"transcription": {"model": "gpt-4o-mini-transcribe"}},
                "output": {"voice": self._voice},
            },
            "tools": [
                {
                    "type": "function",
                    "name": "end_session",
                    "description": "Call after the closing thank-you to end the feedback session.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                }
            ],
        }
