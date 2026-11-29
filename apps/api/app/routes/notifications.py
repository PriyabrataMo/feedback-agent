"""Each member's own email notification preferences in one organisation (app/notifications)."""

from typing import Any

from fastapi import APIRouter, Depends

from .. import api_docs as docs
from .. import notifications
from ..api_models import NotificationPreferences, UpdateNotificationPreferencesBody
from ..state import ServicesDep
from .deps import ActorDep, Body, NotificationsRead, NotificationsWrite, no_store

router = APIRouter(
    prefix="/api/v1/orgs/{org_id}/notifications/preferences", dependencies=[Depends(no_store)]
)


@router.get(
    "",
    **docs.op(
        "getNotificationPreferences",
        "Get your notification preferences",
        tag=docs.NOTIFICATIONS,
        ok=NotificationPreferences,
        description="Which emails you get from this organisation, and the defaults that apply until you "
        "change one. Failing deliveries are only emailed to admins and owners.",
    ),
)
async def get_preferences(
    services: ServicesDep, access: NotificationsRead, actor: ActorDep
) -> dict[str, Any]:
    return await notifications.preferences(services, access, actor)


@router.put(
    "",
    **docs.op(
        "updateNotificationPreferences",
        "Change your notification preferences",
        tag=docs.NOTIFICATIONS,
        ok=NotificationPreferences,
        body=UpdateNotificationPreferencesBody,
        description="Send only the switches that change; the others keep their value.",
    ),
)
async def put_preferences(
    services: ServicesDep, access: NotificationsWrite, actor: ActorDep, body: Body
) -> dict[str, Any]:
    return await notifications.update_preferences(services, access, actor, body)
