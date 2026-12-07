from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin


class OTPVerification(Base, TimestampMixin):
    __tablename__ = "otp_verifications"

    id: Mapped[int] = mapped_column(primary_key=True)

    phone_number: Mapped[str] = mapped_column(
        String(20),
        index=True,
        nullable=False,
    )

    purpose: Mapped[str] = mapped_column(
        String(30),
        index=True,
        nullable=False,
    )

    # Follow this challenge through verification so a later settings change
    # cannot make a demo/test code count as proof of phone ownership.
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    code_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    attempts: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    max_attempts: Mapped[int] = mapped_column(
        Integer,
        default=5,
        nullable=False,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    verification_token_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    verification_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
