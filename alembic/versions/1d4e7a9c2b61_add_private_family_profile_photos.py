"""Add private family profile photo references.

Revision ID: 1d4e7a9c2b61
Revises: 9c6f2a1d4b80
Create Date: 2026-12-05
"""

from alembic import op
import sqlalchemy as sa

revision = "1d4e7a9c2b61"
down_revision = "9c6f2a1d4b80"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("family_members", sa.Column("profile_photo_url", sa.String(length=255), nullable=True))
    op.add_column("family_members", sa.Column("profile_photo_key", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("family_members", "profile_photo_key")
    op.drop_column("family_members", "profile_photo_url")
