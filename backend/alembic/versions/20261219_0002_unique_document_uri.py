"""one document per (tenant_id, uri)

Re-ingesting a uri updates its document. The plain index becomes unique, so two concurrent
ingests of a new uri cannot both create a document (docs/adr/0005-ingestion-consistency.md).
Upgrading fails if a database already holds duplicates: delete the extra documents first.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19 18:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("documents", schema=None) as batch_op:
        batch_op.drop_index("ix_documents_tenant_uri")
        batch_op.create_index("uq_documents_tenant_uri", ["tenant_id", "uri"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("documents", schema=None) as batch_op:
        batch_op.drop_index("uq_documents_tenant_uri")
        batch_op.create_index("ix_documents_tenant_uri", ["tenant_id", "uri"], unique=False)
