"""feedback.knowledge_id: the learned item a rating counts for

Votes for the same question come from different messages and conversations; this column is
what they are counted by. No foreign key: the id is known before the item exists, and it can
be a verified answer or an SQL example.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21 21:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("feedback", schema=None) as batch_op:
        batch_op.add_column(sa.Column("knowledge_id", sa.String(length=36), nullable=True))
        batch_op.create_index("ix_feedback_tenant_knowledge", ["tenant_id", "knowledge_id"])


def downgrade() -> None:
    with op.batch_alter_table("feedback", schema=None) as batch_op:
        batch_op.drop_index("ix_feedback_tenant_knowledge")
        batch_op.drop_column("knowledge_id")
