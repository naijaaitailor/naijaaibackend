"""Add non-destructive family profile archive state.

Revision ID: 8b5e1c7d9a03
Revises: 7a4d90e3c2b1
"""
from alembic import op
import sqlalchemy as sa


revision = "8b5e1c7d9a03"
down_revision = "7a4d90e3c2b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "family_members",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_family_members_archived_at", "family_members", ["archived_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_family_members_archived_at", table_name="family_members")
    op.drop_column("family_members", "archived_at")
