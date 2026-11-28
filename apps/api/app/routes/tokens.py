"""
API tokens, as the dashboard's Settings page manages them. Owners and admins only. Making and revoking a token
is for signed-in people alone: those routes accept no API token, so a token can never mint another
(`TokensAdmin` declares no scope, which is how `org_access` knows). Listing is also open to a token that holds
`tokens:read`, so an agent can see when its own and its siblings' tokens expire. Logic: app/tenancy/api_tokens.py.
"""

from typing import Any

from fastapi import APIRouter, Depends

from .. import api_docs as docs
from ..api_models import ApiToken, ApiTokens, CreatedApiToken, CreateTokenBody
from ..state import ServicesDep
from ..tenancy import api_tokens
from .deps import ActorDep, Body, TokensAdmin, TokensRead, no_store

router = APIRouter(prefix="/api/v1/orgs/{org_id}/tokens", dependencies=[Depends(no_store)])


@router.get(
    "",
    **docs.op(
        "listApiTokens",
        "List the organisation's API tokens",
        tag=docs.TOKENS,
        ok=ApiTokens,
        description="Also lists every scope a new token can be given. Needs a signed-in owner or admin, or an "
        "API token with the `tokens:read` scope (which sees names, scopes and expiry, never a secret).",
    ),
)
async def list_tokens(access: TokensRead, services: ServicesDep) -> dict[str, Any]:
    return await api_tokens.list_tokens(services, access)


@router.post(
    "",
    **docs.op(
        "createApiToken",
        "Create an API token",
        tag=docs.TOKENS,
        status=201,
        ok=CreatedApiToken,
        body=CreateTokenBody,
        description="The answer holds the token once; only its hash is stored. The token acts as the "
        "signed-in user with that user's current role (never above admin) narrowed to `scopes`, and "
        "expires after `expiresInDays` (default 30, at most 365). Needs a signed-in owner or admin.",
        mcp=False,
    ),
)
async def create_token(
    body: Body, access: TokensAdmin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await api_tokens.create_token(
        services,
        actor,
        access,
        body.get("name"),
        body.get("scopes"),
        body.get("expiresInDays"),
    )


@router.delete(
    "/{token_id}",
    **docs.op(
        "revokeApiToken",
        "Revoke an API token",
        tag=docs.TOKENS,
        ok=ApiToken,
        destructive=True,
        description="Stops the token at once. Revoking one that is already revoked changes nothing. "
        "Needs a signed-in owner or admin.",
        mcp=False,
    ),
)
async def revoke_token(
    token_id: str, access: TokensAdmin, actor: ActorDep, services: ServicesDep
) -> dict[str, Any]:
    return await api_tokens.revoke_token(services, actor, access, token_id)
