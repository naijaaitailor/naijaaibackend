from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CommissionRecord(Base):
    __tablename__ = "commission_records"
    __table_args__ = (UniqueConstraint("source_type", "source_id", name="uq_commission_source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    gross_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rate_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    commission_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    refunded_gross_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    refunded_commission_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    fee_policy: Mapped[str | None] = mapped_column(String(32))
    collection_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="uncollected", index=True)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class CommissionLedgerEntry(Base):
    __tablename__ = "commission_ledger_entries"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_commission_ledger_idempotency"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    commission_id: Mapped[int] = mapped_column(ForeignKey("commission_records.id", ondelete="RESTRICT"), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CommissionSettlement(Base):
    __tablename__ = "commission_settlements"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_commission_settlement_idempotency"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(120), unique=True)
    bank_account_id: Mapped[int | None] = mapped_column(ForeignKey("provider_bank_accounts.id", ondelete="RESTRICT"))
    paystack_transfer_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    transfer_code: Mapped[str | None] = mapped_column(String(120), unique=True)
    transfer_status: Mapped[str | None] = mapped_column(String(32))
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    settled_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True))
