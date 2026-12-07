"""Add balanced, idempotent financial journal tables.

Revision ID: 9d4f2a6c8b10
Revises: 8a3c5e7f1b92
"""
from alembic import op
import sqlalchemy as sa

revision = "9d4f2a6c8b10"
down_revision = "8a3c5e7f1b92"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "financial_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("source_type", sa.String(40), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("reference", name="uq_financial_transaction_reference"),
        sa.UniqueConstraint("idempotency_key", name="uq_financial_transaction_idempotency"),
    )
    op.create_index("ix_financial_transaction_source", "financial_transactions", ["source_type", "source_id"])
    op.create_table(
        "financial_postings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("financial_transactions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_code", sa.String(48), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("debit_kobo", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("credit_kobo", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("debit_kobo >= 0 AND credit_kobo >= 0", name="ck_financial_posting_nonnegative"),
        sa.CheckConstraint("(debit_kobo > 0 AND credit_kobo = 0) OR (credit_kobo > 0 AND debit_kobo = 0)", name="ck_financial_posting_one_side"),
    )
    op.create_index("ix_financial_postings_transaction_id", "financial_postings", ["transaction_id"])
    op.create_index("ix_financial_posting_account_owner", "financial_postings", ["account_code", "owner_user_id"])


def downgrade() -> None:
    op.drop_index("ix_financial_posting_account_owner", table_name="financial_postings")
    op.drop_index("ix_financial_postings_transaction_id", table_name="financial_postings")
    op.drop_table("financial_postings")
    op.drop_index("ix_financial_transaction_source", table_name="financial_transactions")
    op.drop_table("financial_transactions")
