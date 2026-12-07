from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin


class TailoringPriceRule(Base, TimestampMixin):
    __tablename__ = "tailoring_price_rules"
    __table_args__ = (UniqueConstraint("state", "garment_type", "material_type", "complexity", name="uq_tailoring_price_rule"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(String(100), nullable=False, default="*")
    garment_type: Mapped[str] = mapped_column(String(100), nullable=False)
    material_type: Mapped[str] = mapped_column(String(100), nullable=False)
    complexity: Mapped[str] = mapped_column(String(40), nullable=False)
    labor_min_kobo: Mapped[int] = mapped_column(Integer, nullable=False)
    labor_max_kobo: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_min_kobo: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    delivery_max_kobo: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    delivery_rate_kobo_per_km: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)


class TailoringQuotation(Base, TimestampMixin):
    __tablename__ = "tailoring_quotations"
    id: Mapped[int] = mapped_column(primary_key=True)
    tailoring_request_id: Mapped[int] = mapped_column(ForeignKey("tailoring_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_kobo: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    responded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
