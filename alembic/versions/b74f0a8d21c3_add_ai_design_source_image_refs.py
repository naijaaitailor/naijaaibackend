"""Persist fabric and style reference image URLs on AI designs.

Revision ID: b74f0a8d21c3
Revises: e91c71d2a640
"""
from alembic import op
import sqlalchemy as sa

revision = "b74f0a8d21c3"
down_revision = "e91c71d2a640"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_designs", sa.Column("fabric_image_url", sa.String(length=1000), nullable=True))
    op.add_column("ai_designs", sa.Column("style_reference_image_url", sa.String(length=1000), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_designs", "style_reference_image_url")
    op.drop_column("ai_designs", "fabric_image_url")
