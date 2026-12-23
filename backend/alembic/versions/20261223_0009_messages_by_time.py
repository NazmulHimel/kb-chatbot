"""messages by tenant and time: the admin statistics and the gap report read one period

The index by conversation gets the time too. Without it SQLite prefers the new index for one
conversation's latest messages (it saves the sort) and reads all messages of the tenant.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-23 22:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_messages_tenant_conversation_created",
        "messages",
        ["tenant_id", "conversation_id", "created_at"],
    )
    op.drop_index("ix_messages_tenant_conversation", table_name="messages")
    op.create_index("ix_messages_tenant_created", "messages", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_messages_tenant_created", table_name="messages")
    op.create_index(
        "ix_messages_tenant_conversation", "messages", ["tenant_id", "conversation_id"]
    )
    op.drop_index("ix_messages_tenant_conversation_created", table_name="messages")
