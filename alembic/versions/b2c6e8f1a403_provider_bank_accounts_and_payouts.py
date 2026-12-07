"""Add encrypted provider beneficiaries, payout tracking and receivables.

Revision ID: b2c6e8f1a403
Revises: a1b5d3f7e902
"""
from alembic import op
import sqlalchemy as sa

revision = "b2c6e8f1a403"
down_revision = "a1b5d3f7e902"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_bank_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("bank_code", sa.String(32), nullable=False),
        sa.Column("bank_name", sa.String(120), nullable=False),
        sa.Column("account_name", sa.String(160), nullable=False),
        sa.Column("account_number_ciphertext", sa.String(512), nullable=False),
        sa.Column("account_number_last4", sa.String(4), nullable=False),
        sa.Column("recipient_code", sa.String(120), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="verified"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_provider_bank_account_user"),
        sa.UniqueConstraint("recipient_code", name="uq_provider_bank_account_recipient"),
    )
    op.create_index("ix_provider_bank_accounts_user_id", "provider_bank_accounts", ["user_id"])
    op.create_table(
        "provider_receivables",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("original_amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("outstanding_amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending_review"),
        sa.Column("review_note", sa.String(500)),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("source_type", "source_id", name="uq_provider_receivable_source"),
    )
    op.create_index("ix_provider_receivable_owner_status", "provider_receivables", ["provider_user_id", "status"])
    op.create_table(
        "provider_payout_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("settlement_id", sa.Integer(), sa.ForeignKey("commission_settlements.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("transfer_reference", sa.String(120), nullable=False),
        sa.Column("event_fingerprint", sa.String(64), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("event_fingerprint", name="uq_provider_payout_event_fingerprint"),
    )
    op.create_index("ix_provider_payout_events_settlement_id", "provider_payout_events", ["settlement_id"])
    op.create_index("ix_provider_payout_events_transfer_reference", "provider_payout_events", ["transfer_reference"])
    op.add_column("commission_settlements", sa.Column("bank_account_id", sa.Integer(), sa.ForeignKey("provider_bank_accounts.id", ondelete="RESTRICT")))
    op.add_column("commission_settlements", sa.Column("paystack_transfer_id", sa.BigInteger()))
    op.add_column("commission_settlements", sa.Column("transfer_code", sa.String(120)))
    op.add_column("commission_settlements", sa.Column("transfer_status", sa.String(32)))
    op.add_column("commission_settlements", sa.Column("failure_reason", sa.String(500)))
    op.create_unique_constraint("uq_commission_settlement_paystack_transfer", "commission_settlements", ["paystack_transfer_id"])
    op.create_unique_constraint("uq_commission_settlement_transfer_code", "commission_settlements", ["transfer_code"])


def downgrade() -> None:
    op.drop_constraint("uq_commission_settlement_transfer_code", "commission_settlements", type_="unique")
    op.drop_constraint("uq_commission_settlement_paystack_transfer", "commission_settlements", type_="unique")
    op.drop_column("commission_settlements", "failure_reason")
    op.drop_column("commission_settlements", "transfer_status")
    op.drop_column("commission_settlements", "transfer_code")
    op.drop_column("commission_settlements", "paystack_transfer_id")
    op.drop_column("commission_settlements", "bank_account_id")
    op.drop_index("ix_provider_payout_events_transfer_reference", table_name="provider_payout_events")
    op.drop_index("ix_provider_payout_events_settlement_id", table_name="provider_payout_events")
    op.drop_table("provider_payout_events")
    op.drop_index("ix_provider_receivable_owner_status", table_name="provider_receivables")
    op.drop_table("provider_receivables")
    op.drop_index("ix_provider_bank_accounts_user_id", table_name="provider_bank_accounts")
    op.drop_table("provider_bank_accounts")
