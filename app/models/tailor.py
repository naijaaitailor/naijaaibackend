from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class Tailor(Base, TimestampMixin):
    __tablename__ = "tailors"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )

    business_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    bio: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    profile_photo_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    state: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    lga: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    address: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    years_of_experience: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    specialization: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    approval_status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False, index=True
    )

    business_latitude: Mapped[float | None] = mapped_column(Float)
    business_longitude: Mapped[float | None] = mapped_column(Float)

    user = relationship(
        "User",
        back_populates="tailor",
    )


class TailorReview(Base, TimestampMixin):
    __tablename__ = "tailor_reviews"
    __table_args__ = (UniqueConstraint("customer_id", "tailor_id", "tailoring_request_id", name="uq_tailor_review_customer_request"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    tailor_id: Mapped[int] = mapped_column(ForeignKey("tailors.id", ondelete="CASCADE"), nullable=False, index=True)
    tailoring_request_id: Mapped[int | None] = mapped_column(ForeignKey("tailoring_requests.id", ondelete="SET NULL"))
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    is_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", index=True)


class TailorPortfolioEntry(Base, TimestampMixin):
    __tablename__ = "tailor_portfolio_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    tailor_id: Mapped[int] = mapped_column(ForeignKey("tailors.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(140), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    specializations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Relative filenames only. Files remain outside /media static serving and
    # are streamed by an authorization checked endpoint.
    images: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    archived_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True))
