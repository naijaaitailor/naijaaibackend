from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class MarketplaceCheckout(Base, TimestampMixin):
    __tablename__ = "marketplace_checkouts"
    __table_args__ = (
        UniqueConstraint("customer_id", "idempotency_key", name="uq_marketplace_checkout_customer_idempotency"),
        Index("ix_marketplace_checkout_customer_status", "customer_id", "status"),
        Index("ix_marketplace_checkout_status_expires", "status", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    payment_method: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    authorization_url: Mapped[str | None] = mapped_column(String(1000))
    access_code: Mapped[str | None] = mapped_column(String(255))
    expires_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    payment_metadata: Mapped[dict | None] = mapped_column(JSON)

    orders = relationship("MarketplaceCheckoutOrder", back_populates="checkout", cascade="all, delete-orphan")


class MarketplaceCheckoutOrder(Base):
    __tablename__ = "marketplace_checkout_orders"
    __table_args__ = (UniqueConstraint("order_id", name="uq_marketplace_checkout_order_order"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    checkout_id: Mapped[int] = mapped_column(ForeignKey("marketplace_checkouts.id", ondelete="CASCADE"), nullable=False, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False)

    checkout = relationship("MarketplaceCheckout", back_populates="orders")
    order = relationship("Order", back_populates="marketplace_checkout_links")
