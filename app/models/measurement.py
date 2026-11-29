from sqlalchemy import Float, ForeignKey, String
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

    user = relationship(
        "User",
        back_populates="measurements",
    )
