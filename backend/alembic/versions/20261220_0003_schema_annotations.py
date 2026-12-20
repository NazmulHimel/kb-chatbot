"""schema annotations: admin descriptions of shop tables and columns

``column_name`` is "" for a description of the whole table, so the unique index covers
table-level rows too (SQLite treats NULLs in a unique index as distinct).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20 17:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "schema_annotations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("table_name", sa.String(length=200), nullable=False),
        sa.Column("column_name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("schema_annotations", schema=None) as batch_op:
        batch_op.create_index(
            "uq_schema_annotations_tenant_table_column",
            ["tenant_id", "table_name", "column_name"],
            unique=True,
        )


def downgrade() -> None:
    with op.batch_alter_table("schema_annotations", schema=None) as batch_op:
        batch_op.drop_index("uq_schema_annotations_tenant_table_column")
    op.drop_table("schema_annotations")
