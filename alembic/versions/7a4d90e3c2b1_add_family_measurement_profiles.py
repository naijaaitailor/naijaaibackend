"""Add family measurement profiles and gender-specific measurements.

Revision ID: 7a4d90e3c2b1
Revises: ce830b1d2a74
"""
from alembic import op
import sqlalchemy as sa


revision = "7a4d90e3c2b1"
down_revision = "ce830b1d2a74"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "family_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("gender", sa.String(length=12), nullable=False),
        sa.Column("age_group", sa.String(length=20), nullable=False),
        sa.Column(
            "preferences",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_family_members_user_id", "family_members", ["user_id"])

    op.add_column(
        "measurements",
        sa.Column(
            "family_member_id",
            sa.Integer(),
            sa.ForeignKey("family_members.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.add_column("measurements", sa.Column("gender", sa.String(length=12), nullable=True))
    op.add_column(
        "measurements",
        sa.Column("unit", sa.String(length=2), nullable=False, server_default="cm"),
    )
    op.add_column(
        "measurements",
        sa.Column(
            "extra_measurements",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column("measurements", sa.Column("inseam", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("thigh", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("wrist", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("bust", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("underbust", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("dress_length", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("skirt_length", sa.Float(), nullable=True))
    op.add_column("measurements", sa.Column("arm_circumference", sa.Float(), nullable=True))
    op.create_index(
        "ix_measurements_family_member_id", "measurements", ["family_member_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_measurements_family_member_id", table_name="measurements")
    for column in (
        "arm_circumference",
        "skirt_length",
        "dress_length",
        "underbust",
        "bust",
        "wrist",
        "thigh",
        "inseam",
        "extra_measurements",
        "unit",
        "gender",
        "family_member_id",
    ):
        op.drop_column("measurements", column)
    op.drop_index("ix_family_members_user_id", table_name="family_members")
    op.drop_table("family_members")
