
"""restore missing otp and refresh token tables

Revision ID: dda13f26bb02
Revises: 52b9332adc9e
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "dda13f26bb02"
down_revision = "52b9332adc9e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = inspector.get_table_names()

    if "otp_verifications" not in tables:
        op.create_table(
            "otp_verifications",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("phone_number", sa.String(20), nullable=False),
            sa.Column("purpose", sa.String(30), nullable=False),
            sa.Column("code_hash", sa.String(64), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("verified_at", sa.DateTime(timezone=True)),
            sa.Column("consumed_at", sa.DateTime(timezone=True)),
            sa.Column("verification_token_hash", sa.String(64)),
            sa.Column("verification_token_expires_at", sa.DateTime(timezone=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    inspector = inspect(bind)
    indexes = {
        index["name"]
        for index in inspector.get_indexes("otp_verifications")
    }

    if "ix_otp_verifications_phone_number" not in indexes:
        op.create_index(
            "ix_otp_verifications_phone_number",
            "otp_verifications",
            ["phone_number"],
        )

    if "ix_otp_verifications_purpose" not in indexes:
        op.create_index(
            "ix_otp_verifications_purpose",
            "otp_verifications",
            ["purpose"],
        )

    inspector = inspect(bind)
    tables = inspector.get_table_names()

    if "refresh_tokens" not in tables:
        op.create_table(
            "refresh_tokens",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                ondelete="CASCADE",
            ),
        )

    inspector = inspect(bind)
    indexes = {
        index["name"]
        for index in inspector.get_indexes("refresh_tokens")
    }

    if "ix_refresh_tokens_user_id" not in indexes:
        op.create_index(
            "ix_refresh_tokens_user_id",
            "refresh_tokens",
            ["user_id"],
        )

    if "ix_refresh_tokens_token_hash" not in indexes:
        op.create_index(
            "ix_refresh_tokens_token_hash",
            "refresh_tokens",
            ["token_hash"],
            unique=True,
        )


def downgrade() -> None:
    # Keep existing authentication records safe.
    # This corrective migration intentionally does not drop tables.
    pass
