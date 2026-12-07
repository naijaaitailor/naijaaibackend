from sqlalchemy import Float, ForeignKey, String, JSON, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class Measurement(Base, TimestampMixin):
    __tablename__ = "measurements"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    family_member_id: Mapped[int | None] = mapped_column(
        ForeignKey("family_members.id", ondelete="CASCADE"), nullable=True, index=True
    )
    gender: Mapped[str | None] = mapped_column(String(12))
    unit: Mapped[str] = mapped_column(
        String(2), default="cm", server_default="cm", nullable=False
    )
    extra_measurements: Mapped[dict] = mapped_column(
        JSON, default=dict, nullable=False, server_default=text("'{}'")
    )

    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    chest: Mapped[float | None] = mapped_column(Float)
    waist: Mapped[float | None] = mapped_column(Float)
    hip: Mapped[float | None] = mapped_column(Float)
    shoulder: Mapped[float | None] = mapped_column(Float)
    sleeve_length: Mapped[float | None] = mapped_column(Float)
    shirt_length: Mapped[float | None] = mapped_column(Float)
    trouser_length: Mapped[float | None] = mapped_column(Float)
    neck: Mapped[float | None] = mapped_column(Float)
    inseam: Mapped[float | None] = mapped_column(Float)
    thigh: Mapped[float | None] = mapped_column(Float)
    wrist: Mapped[float | None] = mapped_column(Float)
    bust: Mapped[float | None] = mapped_column(Float)
    underbust: Mapped[float | None] = mapped_column(Float)
    dress_length: Mapped[float | None] = mapped_column(Float)
    skirt_length: Mapped[float | None] = mapped_column(Float)
    arm_circumference: Mapped[float | None] = mapped_column(Float)
    shirt_length: Mapped[float | None] = mapped_column(Float)
    trouser_length: Mapped[float | None] = mapped_column(Float)

    family_member = relationship("FamilyMember", back_populates="measurements")

    user = relationship(
        "User",
        back_populates="measurements",
    )
