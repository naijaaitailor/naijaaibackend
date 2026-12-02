
from datetime import datetime, timedelta, timezone
import re
import secrets

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    create_access_token,
    generate_otp,
    generate_secure_token,
    hash_otp,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.otp_verification import OTPVerification
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.services.sms.provider import get_sms_provider
from app.services.wallet_service import create_wallet
from app.services.platform_service import attach_referral, get_platform_config


def normalize_phone(phone_number: str) -> str:
    """Remove common phone formatting while preserving the country prefix.

    We deliberately do not infer a country code: ``080...`` and ``+23480...``
    are only equivalent when the caller's country is known.
    """
    value = phone_number.strip()
    if value.startswith("00"):
        value = "+" + value[2:]
    if value.startswith("+"):
        digits = re.sub(r"[\s()./-]", "", value[1:])
        normalized = "+" + digits
        if not re.fullmatch(r"\+[0-9]{7,19}", normalized):
            raise HTTPException(status_code=422, detail="Invalid phone number.")
        return normalized
    digits = re.sub(r"[\s()./-]", "", value)
    if not re.fullmatch(r"[0-9]{7,20}", digits):
        raise HTTPException(status_code=422, detail="Invalid phone number.")
    return digits


def _as_utc(value: datetime) -> datetime:
    """SQLite may return naive datetimes for timezone-aware columns."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _hash_password_for_storage(password: str) -> str:
    try:
        return hash_password(password)
    except ValueError as exc:
        # bcrypt limits input to 72 UTF-8 bytes; Pydantic's character limit
        # alone does not enforce that for multibyte passwords.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Password cannot exceed 72 UTF-8 bytes.",
        ) from exc


def get_user_by_phone(
    db: Session,
    phone_number: str,
) -> User | None:
    return (
        db.query(User)
        .filter(User.phone_number == normalize_phone(phone_number))
        .first()
    )

def _check_otp_test_key(test_key: str | None) -> None:
    """Require the private key whenever temporary OTP test mode is active."""
    if not settings.OTP_TEST_MODE:
        return

    configured_key = settings.OTP_TEST_KEY

    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OTP testing mode is not configured securely.",
        )

    if not test_key or not secrets.compare_digest(
        test_key,
        configured_key,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid OTP testing key.",
        )
def request_otp(
    db: Session,
    phone_number: str,
    purpose: str,
    test_key: str | None = None,
) -> None:
    _check_otp_test_key(test_key)

    phone_number = normalize_phone(phone_number)
    now = datetime.now(timezone.utc)

    if purpose == "registration":
        if get_user_by_phone(db, phone_number):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this phone number already exists.",
            )

    elif purpose == "password_reset":
        if not get_user_by_phone(db, phone_number):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No account exists for this phone number.",
            )

    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported OTP purpose.",
        )

    recent = (
        db.query(OTPVerification)
        .filter(
            OTPVerification.phone_number == phone_number,
            OTPVerification.purpose == purpose,
            OTPVerification.created_at
            >= now - timedelta(
                seconds=settings.OTP_RESEND_COOLDOWN_SECONDS
            ),
            OTPVerification.consumed_at.is_(None),
        )
        .order_by(OTPVerification.created_at.desc())
        .first()
    )

    if recent:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Please wait before requesting another OTP.",
        )

    # Only the newest challenge for a purpose may be used.
    db.query(OTPVerification).filter(
        OTPVerification.phone_number == phone_number,
        OTPVerification.purpose == purpose,
        OTPVerification.consumed_at.is_(None),
    ).update(
        {OTPVerification.consumed_at: now},
        synchronize_session=False,
    )

    # Fixed OTP only in protected testing mode.
    otp = (
        settings.OTP_TEST_CODE
        if settings.OTP_TEST_MODE
        else generate_otp()
    )

    verification = OTPVerification(
        phone_number=phone_number,
        purpose=purpose,
        code_hash=hash_otp(otp),
        attempts=0,
        max_attempts=settings.OTP_MAX_ATTEMPTS,
        expires_at=now + timedelta(
            minutes=settings.OTP_EXPIRE_MINUTES
        ),
    )

    try:
        db.add(verification)
        db.commit()
    except Exception:
        db.rollback()
        raise

    # SMS is sent only during normal production operation.
    if not settings.OTP_TEST_MODE:
        get_sms_provider().send_otp(phone_number, otp)
def verify_otp(
    db: Session,
    phone_number: str,
    purpose: str,
    code: str,
    test_key: str | None = None,
) -> tuple[str, int]:
    _check_otp_test_key(test_key)

    phone_number = normalize_phone(phone_number)
    now = datetime.now(timezone.utc)

    verification = (
        db.query(OTPVerification)
        .filter(
            OTPVerification.phone_number == phone_number,
            OTPVerification.purpose == purpose,
            OTPVerification.consumed_at.is_(None),
        )
        .order_by(OTPVerification.created_at.desc())
        .with_for_update()
        .first()
    )

    if not verification:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active OTP verification was found.",
        )

    if _as_utc(verification.expires_at) <= now:
        verification.consumed_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OTP has expired.",
        )

    if verification.attempts >= verification.max_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Maximum OTP attempts exceeded.",
        )

    if verification.verified_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OTP has already been used.",
        )

    if verification.code_hash != hash_otp(code):
        verification.attempts += 1

        if verification.attempts >= verification.max_attempts:
            verification.consumed_at = now

        db.commit()

        if verification.attempts >= verification.max_attempts:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum OTP attempts exceeded.",
            )

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OTP.",
        )

    verification.verified_at = now

    verification_token = generate_secure_token()
    verification.verification_token_hash = hash_token(
        verification_token
    )
    verification.verification_token_expires_at = (
        now + timedelta(minutes=10)
    )

    db.commit()

    return verification_token, 600
def _get_verified_token(
    db: Session,
    phone_number: str,
    purpose: str,
    verification_token: str,
) -> OTPVerification:
    phone_number = normalize_phone(phone_number)
    token_hash = hash_token(verification_token)
    now = datetime.now(timezone.utc)

    verification = (
        db.query(OTPVerification)
        .filter(
            OTPVerification.phone_number == phone_number,
            OTPVerification.purpose == purpose,
            OTPVerification.verification_token_hash == token_hash,
            OTPVerification.verified_at.is_not(None),
            OTPVerification.consumed_at.is_(None),
        )
        .with_for_update()
        .first()
    )

    if not verification:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification token.",
        )

    if (
        verification.verification_token_expires_at is None
        or _as_utc(verification.verification_token_expires_at) <= now
    ):
        verification.consumed_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification token has expired.",
        )

    return verification


def create_user(
    db: Session,
    phone_number: str,
    password: str,
    verification_token: str,
    email: str | None = None,
    referral_code: str | None = None,
) -> User:
    phone_number = normalize_phone(phone_number)

    try:
        verification = _get_verified_token(
            db,
            phone_number,
            "registration",
            verification_token,
        )

        if get_user_by_phone(db, phone_number):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this phone number already exists.",
            )

        user = User(
            phone_number=phone_number,
            password_hash=_hash_password_for_storage(password),
            role_customer=True,
            role_tailor=False,
            is_active=True,
            is_phone_verified=True,
            email=email.strip().lower() if email else None,
        )

        db.add(user)

        # Obtain the new user ID without committing yet.
        db.flush()

        # Automatically create the user's zero-balance NGN wallet.
        create_wallet(db, user.id)

        attach_referral(
            db,
            user.id,
            referral_code,
            get_platform_config(db),
        )

        # Consume the OTP verification token in the same transaction.
        verification.consumed_at = datetime.now(timezone.utc)

        # User, wallet and token consumption commit together.
        db.commit()
        db.refresh(user)

        return user

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError as exc:
        db.rollback()

        # A concurrent registration may have claimed the same phone.
        if get_user_by_phone(db, phone_number):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this phone number already exists.",
            ) from exc

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Registration conflicted with an existing record. Please try again.",
        ) from exc

    except Exception:
        db.rollback()
        raise


def _create_refresh_token(
    db: Session,
    user_id: int,
) -> str:
    raw_token = generate_secure_token()

    token = RefreshToken(
        user_id=user_id,
        token_hash=hash_token(raw_token),
        expires_at=datetime.now(timezone.utc)
        + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )

    try:
        db.add(token)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return raw_token


def issue_tokens(
    db: Session,
    user: User,
) -> tuple[str, str]:
    access_token = create_access_token(user.id)
    refresh_token = _create_refresh_token(db, user.id)

    return access_token, refresh_token


def login_user(
    db: Session,
    phone_number: str,
    password: str,
) -> tuple[User, str, str]:
    user = get_user_by_phone(db, phone_number)

    if not user or not user.password_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid phone number or password.",
        )

    if not verify_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid phone number or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive.",
        )

    access_token, refresh_token = issue_tokens(db, user)

    return user, access_token, refresh_token


def refresh_session(
    db: Session,
    raw_refresh_token: str,
) -> tuple[User, str, str]:
    token_hash = hash_token(raw_refresh_token)
    now = datetime.now(timezone.utc)

    try:
        stored = (
            db.query(RefreshToken)
            .filter(
                RefreshToken.token_hash == token_hash,
                RefreshToken.revoked_at.is_(None),
            )
            .with_for_update()
            .first()
        )

        if not stored:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token.",
            )

        if _as_utc(stored.expires_at) <= now:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token has expired.",
            )

        user = (
            db.query(User)
            .filter(User.id == stored.user_id)
            .first()
        )

        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User account is unavailable.",
            )

        # Revoke the old token before issuing its replacement.
        stored.revoked_at = now
        db.flush()

        new_access_token = create_access_token(user.id)
        new_refresh_token = generate_secure_token()

        replacement = RefreshToken(
            user_id=user.id,
            token_hash=hash_token(new_refresh_token),
            expires_at=now + timedelta(
                days=settings.REFRESH_TOKEN_EXPIRE_DAYS
            ),
        )

        db.add(replacement)
        db.commit()

        return user, new_access_token, new_refresh_token

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise


def logout(
    db: Session,
    raw_refresh_token: str,
) -> None:
    token_hash = hash_token(raw_refresh_token)

    stored = (
        db.query(RefreshToken)
        .filter(
            RefreshToken.token_hash == token_hash,
            RefreshToken.revoked_at.is_(None),
        )
        .first()
    )

    if stored:
        stored.revoked_at = datetime.now(timezone.utc)

        try:
            db.commit()
        except Exception:
            db.rollback()
            raise


def confirm_password_reset(
    db: Session,
    phone_number: str,
    reset_token: str,
    new_password: str,
) -> User:
    phone_number = normalize_phone(phone_number)

    try:
        verification = _get_verified_token(
            db,
            phone_number,
            "password_reset",
            reset_token,
        )

        user = get_user_by_phone(db, phone_number)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User account not found.",
            )

        user.password_hash = _hash_password_for_storage(new_password)
        user.is_phone_verified = True

        verification.consumed_at = datetime.now(timezone.utc)

        db.query(RefreshToken).filter(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        ).update(
            {
                RefreshToken.revoked_at: datetime.now(timezone.utc)
            },
            synchronize_session=False,
        )

        db.commit()
        db.refresh(user)

        return user

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise
