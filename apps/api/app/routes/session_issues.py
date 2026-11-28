"""
Send one session to a tracker by hand: read the issue it would make, then make it with the text the person settled
on (app/integrations/issues.py). The routes are thin; the rules, and the audit event, live there.
"""

from typing import Any

from fastapi import APIRouter, Depends

from .. import api_docs as docs
from ..api_models import CreateIssueBody, IssueDraft, IssueQueued
from ..integrations import issues
from ..state import ServicesDep
from .deps import ActorDep, Body, IdemDep, SessionsRead, SessionsWrite, no_store

router = APIRouter(
    prefix="/api/v1/orgs/{org_id}/sessions/{session_id}", dependencies=[Depends(no_store)]
)


@router.get(
    "/issue-draft",
    **docs.op(
        "getSessionIssueDraft",
        "Get the issue a session would make",
        tag=docs.SESSIONS,
        ok=IssueDraft,
        description="The title and the Markdown body the trackers would receive for this session, as the "
        "summary wrote them, and the project's active Linear and GitHub destinations it can be sent to. "
        "Read it, change it, and send it with `createSessionIssue`. 409 `session_not_ended` while "
        "the session is still recording, and 409 `summary_pending` until the summary has been written.",
    ),
)
async def issue_draft(
    session_id: str, services: ServicesDep, access: SessionsRead
) -> dict[str, Any]:
    return await issues.draft(services, access, session_id)


@router.post(
    "/issues",
    **docs.op(
        "createSessionIssue",
        "Send a session to a tracker",
        tag=docs.SESSIONS,
        status=202,
        ok=IssueQueued,
        body=CreateIssueBody,
        description="Queues one issue in one of the project's active Linear or GitHub destinations, with the "
        "title and body you give (start from `getSessionIssueDraft`). The tracker makes it a moment later: "
        "the answer is 202, and the issue then shows under the session's `tickets`. Each call makes a new "
        "issue, up to 10 per session; send an `Idempotency-Key` so a retry does not make a second one. "
        "409 `destination_unavailable` when the destination is paused or its connection needs reconnecting.",
    ),
)
async def create_issue(
    session_id: str,
    body: Body,
    access: SessionsWrite,
    actor: ActorDep,
    services: ServicesDep,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access,
        lambda: issues.create(
            services,
            actor,
            access,
            session_id,
            body.get("destinationId"),
            body.get("title"),
            body.get("body"),
        ),
    )
