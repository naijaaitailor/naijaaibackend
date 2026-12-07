"""Add auditable, idempotent refund requests and provider status tracking.

Revision ID: a1b5d3f7e902
Revises: 9d4f2a6c8b10
"""
from alembic import op
import sqlalchemy as sa

revision = "a1b5d3f7e902"
down_revision = "9d4f2a6c8b10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "financial_refunds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("payment_reference", sa.String(120), nullable=False),
        sa.Column("payment_method", sa.String(16), nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("provider_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("commission_id", sa.Integer(), sa.ForeignKey("commission_records.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="requested"),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("provider_refund_id", sa.String(120), unique=True),
        sa.Column("provider_status", sa.String(32)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("reference", name="uq_financial_refund_reference"),
        sa.UniqueConstraint("idempotency_key", name="uq_financial_refund_idempotency"),
    )
    op.create_index("ix_financial_refund_status", "financial_refunds", ["status"])
    op.create_index("ix_financial_refund_source", "financial_refunds", ["source_type", "source_id"])
    op.create_index("ix_financial_refunds_customer_id", "financial_refunds", ["customer_id"])
    op.create_index("ix_financial_refunds_provider_user_id", "financial_refunds", ["provider_user_id"])


def downgrade() -> None:
    op.drop_index("ix_financial_refunds_provider_user_id", table_name="financial_refunds")
    op.drop_index("ix_financial_refunds_customer_id", table_name="financial_refunds")
    op.drop_index("ix_financial_refund_source", table_name="financial_refunds")
    op.drop_index("ix_financial_refund_status", table_name="financial_refunds")
    op.drop_table("financial_refunds")
