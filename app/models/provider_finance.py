from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ProviderBankAccount(Base):
    __tablename__ = "provider_bank_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_provider_bank_account_user"),
        UniqueConstraint("recipient_code", name="uq_provider_bank_account_recipient"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    bank_code: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_number_ciphertext: Mapped[str] = mapped_column(String(512), nullable=False)
    account_number_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    recipient_code: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="verified")
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ProviderReceivable(Base):
    __tablename__ = "provider_receivables"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", name="uq_provider_receivable_source"),
        Index("ix_provider_receivable_owner_status", "provider_user_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[int] = mapped_column(nullable=False)
    original_amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    outstanding_amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_review")
    review_note: Mapped[str | None] = mapped_column(String(500))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ProviderPayoutEvent(Base):
    __tablename__ = "provider_payout_events"
    __table_args__ = (UniqueConstraint("event_fingerprint", name="uq_provider_payout_event_fingerprint"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    settlement_id: Mapped[int] = mapped_column(ForeignKey("commission_settlements.id", ondelete="RESTRICT"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    transfer_reference: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    event_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
