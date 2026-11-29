"""persist order payment state, history timestamps and idempotency keys

Revision ID: d6a9c1e4f520
Revises: b83e1a74d5c2
"""
from alembic import op
import sqlalchemy as sa


revision = "d6a9c1e4f520"
down_revision = "b83e1a74d5c2"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("orders") as batch:
        batch.add_column(sa.Column("payment_method", sa.String(32), nullable=False, server_default="manual"))
        batch.add_column(sa.Column("payment_status", sa.String(24), nullable=False, server_default="pending"))
        batch.add_column(sa.Column("idempotency_key", sa.String(80), nullable=True))
        batch.add_column(sa.Column("request_hash", sa.String(64), nullable=True))
        batch.create_unique_constraint("uq_orders_customer_idempotency", ["customer_id", "idempotency_key"])
    with op.batch_alter_table("order_status_events") as batch:
        batch.add_column(sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
        batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))


def downgrade():
    with op.batch_alter_table("order_status_events") as batch:
        batch.drop_column("updated_at")
        batch.drop_column("created_at")
    with op.batch_alter_table("orders") as batch:
        batch.drop_constraint("uq_orders_customer_idempotency", type_="unique")
        batch.drop_column("request_hash")
        batch.drop_column("idempotency_key")
        batch.drop_column("payment_status")
        batch.drop_column("payment_method")
