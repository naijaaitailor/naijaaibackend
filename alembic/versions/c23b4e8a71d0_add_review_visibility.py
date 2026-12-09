"""add reversible tailor review visibility moderation

Revision ID: c23b4e8a71d0
Revises: d1f6a9c3b420
"""
from alembic import op
import sqlalchemy as sa


revision = "c23b4e8a71d0"
down_revision = "d1f6a9c3b420"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tailor_reviews", sa.Column("is_visible", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.create_index("ix_tailor_reviews_is_visible", "tailor_reviews", ["is_visible"])


def downgrade() -> None:
    op.drop_index("ix_tailor_reviews_is_visible", table_name="tailor_reviews")
    op.drop_column("tailor_reviews", "is_visible")
