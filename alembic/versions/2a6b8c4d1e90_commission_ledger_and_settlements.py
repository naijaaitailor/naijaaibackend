"""Add commission snapshots, ledger and settlement records.

Revision ID: 2a6b8c4d1e90
Revises: 1d4e7a9c2b61
"""
from alembic import op
import sqlalchemy as sa

revision = "2a6b8c4d1e90"
down_revision = "1d4e7a9c2b61"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "commission_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("provider_type", sa.String(16), nullable=False),
        sa.Column("provider_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("gross_kobo", sa.BigInteger(), nullable=False),
        sa.Column("rate_bps", sa.Integer(), nullable=False),
        sa.Column("commission_kobo", sa.BigInteger(), nullable=False),
        sa.Column("refunded_gross_kobo", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("refunded_commission_kobo", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("fee_policy", sa.String(32)),
        sa.Column("collection_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(24), nullable=False, server_default="uncollected"),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("source_type", "source_id", name="uq_commission_source"),
    )
    op.create_index("ix_commission_records_source_type", "commission_records", ["source_type"])
    op.create_index("ix_commission_records_provider_type", "commission_records", ["provider_type"])
    op.create_index("ix_commission_records_provider_user_id", "commission_records", ["provider_user_id"])
    op.create_index("ix_commission_records_status", "commission_records", ["status"])
    op.create_table(
        "commission_ledger_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("commission_id", sa.Integer(), sa.ForeignKey("commission_records.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("entry_type", sa.String(32), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("details", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_commission_ledger_idempotency"),
    )
    op.create_index("ix_commission_ledger_entries_commission_id", "commission_ledger_entries", ["commission_id"])
    op.create_table(
        "commission_settlements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_type", sa.String(16), nullable=False),
        sa.Column("provider_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("reference", sa.String(120), unique=True),
        sa.Column("notes", sa.String(500)),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("idempotency_key", name="uq_commission_settlement_idempotency"),
    )
    op.create_index("ix_commission_settlements_provider_type", "commission_settlements", ["provider_type"])
    op.create_index("ix_commission_settlements_provider_user_id", "commission_settlements", ["provider_user_id"])
    op.create_index("ix_commission_settlements_status", "commission_settlements", ["status"])


def downgrade() -> None:
    op.drop_index("ix_commission_settlements_status", table_name="commission_settlements")
    op.drop_index("ix_commission_settlements_provider_user_id", table_name="commission_settlements")
    op.drop_index("ix_commission_settlements_provider_type", table_name="commission_settlements")
    op.drop_table("commission_settlements")
    op.drop_index("ix_commission_ledger_entries_commission_id", table_name="commission_ledger_entries")
    op.drop_table("commission_ledger_entries")
    op.drop_index("ix_commission_records_status", table_name="commission_records")
    op.drop_index("ix_commission_records_provider_user_id", table_name="commission_records")
    op.drop_index("ix_commission_records_provider_type", table_name="commission_records")
    op.drop_index("ix_commission_records_source_type", table_name="commission_records")
    op.drop_table("commission_records")
