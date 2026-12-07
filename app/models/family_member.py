from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, JSON, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class FamilyMember(Base, TimestampMixin):
    __tablename__ = "family_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    gender: Mapped[str] = mapped_column(String(12), nullable=False)
    age_group: Mapped[str] = mapped_column(String(20), nullable=False)
    preferences: Mapped[dict] = mapped_column(
        JSON, default=dict, nullable=False, server_default=text("'{}'")
    )
    profile_photo_url: Mapped[str | None] = mapped_column(String(255))
    profile_photo_key: Mapped[str | None] = mapped_column(String(255))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    measurements = relationship(
        "Measurement", back_populates="family_member", cascade="all, delete-orphan"
    )
