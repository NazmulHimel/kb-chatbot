"""Who may see a conversation."""

from __future__ import annotations

from kbbot.core.errors import NotFound
from kbbot.domain.models import Conversation
from kbbot.domain.ports import ConversationRepository


async def find_conversation(
    conversations: ConversationRepository,
    tenant_id: str,
    conversation_id: str,
    user_id: str | None,
) -> Conversation:
    """The conversation, or :class:`NotFound`.

    Another user's conversation looks the same as a missing one. A conversation started
    without a user id can be opened by anyone in the tenant who knows its id.
    """
    found = await conversations.get_conversation(tenant_id, conversation_id)
    if found is None or (found.user_id is not None and found.user_id != user_id):
        raise NotFound(f"Conversation {conversation_id!r} not found")
    return found
