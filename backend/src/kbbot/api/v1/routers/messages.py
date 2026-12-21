"""Rate an answer."""

from __future__ import annotations

from fastapi import APIRouter

from kbbot.api.deps import ContainerDep, TenantDep, UserDep
from kbbot.api.schemas.feedback import FeedbackOut, FeedbackRequest

router = APIRouter(prefix="/messages", tags=["chat"])


@router.post("/{message_id}/feedback", response_model=FeedbackOut)
async def rate_message(
    message_id: str,
    body: FeedbackRequest,
    container: ContainerDep,
    tenant_id: TenantDep,
    user_id: UserDep,
) -> FeedbackOut:
    """Rate an answer (`message_id` of the `meta` event). Rating it again replaces the user's
    earlier rating; 404 if it is not an answer in a conversation the user can see."""
    feedback = await container.record_feedback.execute(
        tenant_id, message_id, body.rating, user_id=user_id, comment=body.comment
    )
    return FeedbackOut.of(feedback)
