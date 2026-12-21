"""outdated: the document a verified answer is based on has changed or is gone

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-21 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("verified_answers", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("outdated", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("verified_answers", schema=None) as batch_op:
        batch_op.drop_column("outdated")
