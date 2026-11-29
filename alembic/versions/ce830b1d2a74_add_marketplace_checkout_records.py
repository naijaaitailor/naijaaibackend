"""Add shared marketplace checkout and seller-order links.

Revision ID: ce830b1d2a74
Revises: b74f0a8d21c3
"""
from alembic import op
import sqlalchemy as sa

revision = "ce830b1d2a74"
down_revision = "b74f0a8d21c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "marketplace_checkouts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reference", sa.String(length=80), nullable=False),
        sa.Column("idempotency_key", sa.String(length=80), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="NGN"),
        sa.Column("payment_method", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("authorization_url", sa.String(length=1000)),
        sa.Column("access_code", sa.String(length=255)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("payment_metadata", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("customer_id", "idempotency_key", name="uq_marketplace_checkout_customer_idempotency"),
    )
    op.create_index("ix_marketplace_checkouts_customer_id", "marketplace_checkouts", ["customer_id"])
    op.create_index("ix_marketplace_checkouts_reference", "marketplace_checkouts", ["reference"], unique=True)
    op.create_index("ix_marketplace_checkouts_status", "marketplace_checkouts", ["status"])
    op.create_index("ix_marketplace_checkout_customer_status", "marketplace_checkouts", ["customer_id", "status"])
    op.create_index("ix_marketplace_checkout_status_expires", "marketplace_checkouts", ["status", "expires_at"])
    op.create_table(
        "marketplace_checkout_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("checkout_id", sa.Integer(), sa.ForeignKey("marketplace_checkouts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False),
        sa.UniqueConstraint("order_id", name="uq_marketplace_checkout_order_order"),
    )
    op.create_index("ix_marketplace_checkout_orders_checkout_id", "marketplace_checkout_orders", ["checkout_id"])


def downgrade() -> None:
    op.drop_index("ix_marketplace_checkout_orders_checkout_id", table_name="marketplace_checkout_orders")
    op.drop_table("marketplace_checkout_orders")
    op.drop_index("ix_marketplace_checkout_status_expires", table_name="marketplace_checkouts")
    op.drop_index("ix_marketplace_checkout_customer_status", table_name="marketplace_checkouts")
    op.drop_index("ix_marketplace_checkouts_status", table_name="marketplace_checkouts")
    op.drop_index("ix_marketplace_checkouts_reference", table_name="marketplace_checkouts")
    op.drop_index("ix_marketplace_checkouts_customer_id", table_name="marketplace_checkouts")
    op.drop_table("marketplace_checkouts")
