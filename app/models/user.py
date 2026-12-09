
from enum import Enum

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class UserRole(str, Enum):
    CUSTOMER = "customer"
    TAILOR = "tailor"


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    phone_number: Mapped[str] = mapped_column(
        String(20),
        unique=True,
        index=True,
        nullable=False,
    )

    email: Mapped[str | None] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=True,
    )

    password_hash: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    role_customer: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    role_tailor: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    is_phone_verified: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Nullable for ordinary customers/providers. Existing administrator rows
    # are backfilled as operations_admin; super access requires verification.
    admin_role: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)

    profile = relationship(
        "Profile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    address = relationship(
        "Address",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    measurements = relationship(
        "Measurement",
        back_populates="user",
        cascade="all, delete-orphan",
    )

    tailor = relationship(
        "Tailor",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
