"""widget_keys: which websites may embed the chat, and whether its visitors may use shop data

The public key is in the embedding page; it alone names the tenant, so it is unique across
tenants. Shop data is off by default (design decision 4).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-23 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "widget_keys",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("public_key", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("allowed_origins", sa.JSON(), nullable=False),
        sa.Column("allow_shop_data", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("widget_keys", schema=None) as batch_op:
        batch_op.create_index("uq_widget_keys_public_key", ["public_key"], unique=True)
        batch_op.create_index("ix_widget_keys_tenant", ["tenant_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("widget_keys", schema=None) as batch_op:
        batch_op.drop_index("ix_widget_keys_tenant")
        batch_op.drop_index("uq_widget_keys_public_key")
    op.drop_table("widget_keys")
