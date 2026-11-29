
"""add email to users

Revision ID: ee9acf077217
Revises: dda13f26bb02
Create Date: 2026-10-30 06:37:23.074109

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Alembic revision identifiers
revision: str = "ee9acf077217"
down_revision: Union[str, Sequence[str], None] = "dda13f26bb02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add optional unique email address to existing users."""

    op.add_column(
        "users",
        sa.Column(
            "email",
            sa.String(length=255),
            nullable=True,
        ),
    )

    op.create_index(
        "ix_users_email",
        "users",
        ["email"],
        unique=True,
    )


def downgrade() -> None:
    """Remove email column and its unique index."""

    op.drop_index(
        "ix_users_email",
        table_name="users",
    )

    op.drop_column(
        "users",
        "email",
    )
