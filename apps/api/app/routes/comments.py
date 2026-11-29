"""
Comments on a session: what the team says about a report, optionally pinned to a moment of its recording, with
@mentions of teammates (app/tenancy/comments.py). Anyone who can see the session reads them; a member writes them.
"""

from typing import Any

from fastapi import APIRouter, Depends

from .. import api_docs as docs
from ..api_models import Comment, Comments, CreateCommentBody, UpdateCommentBody
from ..state import ServicesDep
from ..tenancy import comments
from .deps import ActorDep, Body, CommentsRead, CommentsWrite, IdemDep, no_store

router = APIRouter(
    prefix="/api/v1/orgs/{org_id}/sessions/{session_id}/comments",
    dependencies=[Depends(no_store)],
)


@router.get(
    "",
    **docs.op(
        "listSessionComments",
        "List a session's comments",
        tag=docs.COMMENTS,
        ok=Comments,
        description="Oldest first, at most 500. A comment pinned to a moment has `atMs`, the milliseconds "
        "from the start of the recording; one about the whole session has `null`.",
    ),
)
async def list_comments(
    session_id: str, services: ServicesDep, access: CommentsRead
) -> dict[str, Any]:
    return {"comments": await comments.list_comments(services, access, session_id)}


@router.post(
    "",
    **docs.op(
        "createSessionComment",
        "Comment on a session",
        tag=docs.COMMENTS,
        status=201,
        ok=Comment,
        body=CreateCommentBody,
        description="Add a comment, optionally pinned to a moment of the recording (`atMs`) and mentioning "
        "members by user id (`mentions`, from the members list): each mentioned member who has not turned "
        "mention emails off is emailed. Nothing is read out of the text, so write names as you like.",
    ),
)
async def create_comment(
    session_id: str,
    body: Body,
    access: CommentsWrite,
    actor: ActorDep,
    services: ServicesDep,
    idem: IdemDep,
) -> dict[str, Any]:
    return await idem.run(
        access, lambda: comments.create(services, actor, access, session_id, body)
    )


@router.patch(
    "/{comment_id}",
    **docs.op(
        "updateSessionComment",
        "Edit a comment",
        tag=docs.COMMENTS,
        ok=Comment,
        body=UpdateCommentBody,
        description="Only the author can edit a comment. People mentioned for the first time are emailed; "
        "the ones who were already mentioned are not emailed again.",
    ),
)
async def update_comment(
    session_id: str,
    comment_id: str,
    body: Body,
    access: CommentsWrite,
    actor: ActorDep,
    services: ServicesDep,
) -> dict[str, Any]:
    return await comments.update(services, actor, access, session_id, comment_id, body)


@router.delete(
    "/{comment_id}",
    **docs.op(
        "deleteSessionComment",
        "Delete a comment",
        tag=docs.COMMENTS,
        status=204,
        destructive=True,
        description="The author can delete their own comment. An owner or admin signed in at a browser can "
        "delete anyone's; an API token can only delete comments of the person it acts for.",
    ),
)
async def delete_comment(
    session_id: str,
    comment_id: str,
    access: CommentsWrite,
    actor: ActorDep,
    services: ServicesDep,
) -> None:
    await comments.delete(services, actor, access, session_id, comment_id)
