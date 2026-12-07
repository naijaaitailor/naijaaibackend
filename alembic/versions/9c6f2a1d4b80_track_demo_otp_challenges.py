"""Track development demo OTP challenges without treating them as verified.

Revision ID: 9c6f2a1d4b80
Revises: 8b5e1c7d9a03
"""
from alembic import op
import sqlalchemy as sa


revision = "9c6f2a1d4b80"
down_revision = "8b5e1c7d9a03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "otp_verifications",
        sa.Column(
            "is_demo",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("otp_verifications", "is_demo")
