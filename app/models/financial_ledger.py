from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class FinancialTransaction(Base):
    __tablename__ = "financial_transactions"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_financial_transaction_reference"),
        UniqueConstraint("idempotency_key", name="uq_financial_transaction_idempotency"),
        Index("ix_financial_transaction_source", "source_type", "source_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[int | None] = mapped_column(nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    postings = relationship("FinancialPosting", back_populates="transaction", cascade="all, delete-orphan")


class FinancialPosting(Base):
    __tablename__ = "financial_postings"
    __table_args__ = (
        CheckConstraint("debit_kobo >= 0 AND credit_kobo >= 0", name="ck_financial_posting_nonnegative"),
        CheckConstraint("(debit_kobo > 0 AND credit_kobo = 0) OR (credit_kobo > 0 AND debit_kobo = 0)", name="ck_financial_posting_one_side"),
        Index("ix_financial_posting_account_owner", "account_code", "owner_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("financial_transactions.id", ondelete="RESTRICT"), nullable=False, index=True)
    account_code: Mapped[str] = mapped_column(String(48), nullable=False)
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    debit_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    credit_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    transaction = relationship("FinancialTransaction", back_populates="postings")


class FinancialRefund(Base):
    __tablename__ = "financial_refunds"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_financial_refund_reference"),
        UniqueConstraint("idempotency_key", name="uq_financial_refund_idempotency"),
        Index("ix_financial_refund_status", "status"),
        Index("ix_financial_refund_source", "source_type", "source_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[int] = mapped_column(nullable=False)
    payment_reference: Mapped[str] = mapped_column(String(120), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(16), nullable=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    commission_id: Mapped[int] = mapped_column(ForeignKey("commission_records.id", ondelete="RESTRICT"), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="requested", index=True)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    provider_refund_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    provider_status: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    completed_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True))
