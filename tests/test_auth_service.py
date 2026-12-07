from datetime import datetime, timedelta, timezone

import bcrypt
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints.auth import login as login_endpoint
from app.core.database import Base
from app.core.config import Settings, settings
from app.core.security import hash_password, hash_token, verify_password
from app.models.otp_verification import OTPVerification
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.models.wallet import Wallet
from app.schemas.auth import LoginRequest
from app.services import auth_service
from app.services.sms.console import ConsoleSMSProvider


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


class _Sms:
    def __init__(self):
        self.last_code = None

    def send_otp(self, phone_number, code):
        self.last_code = code


def _verified_registration(db, monkeypatch, phone="+2348000000001"):
    sms = _Sms()
    monkeypatch.setattr(auth_service.settings, "OTP_DEMO_REGISTRATION_MODE", False)
    monkeypatch.setattr(auth_service.settings, "OTP_TEST_MODE", False)
    monkeypatch.setattr(auth_service, "get_sms_provider", lambda: sms)
    auth_service.request_otp(db, phone, "registration")
    token, _ = auth_service.verify_otp(db, phone, "registration", sms.last_code)
    return token


def test_phone_formatting_and_existing_bcrypt_hash_compatibility():
    assert auth_service.normalize_phone(" +234 (800) 123-4567 ") == "+2348001234567"
    assert auth_service.normalize_phone("002348001234567") == "+2348001234567"
    existing_bcrypt_hash = bcrypt.hashpw(
        b"existing-password", bcrypt.gensalt()
    ).decode("ascii")
    assert verify_password("existing-password", existing_bcrypt_hash)
    assert not verify_password("wrong-password", existing_bcrypt_hash)


def test_login_success_wrong_password_unknown_phone_and_format(db):
    user = User(
        phone_number="+2348000000001",
        password_hash=hash_password("valid-password"),
        is_active=True,
    )
    db.add(user)
    db.flush()
    db.add(Wallet(user_id=user.id, wallet_number="829999999999", currency="NGN", balance_kobo=0))
    db.commit()

    logged_in, access, refresh = auth_service.login_user(
        db, "+234 (800) 000-0001", "valid-password"
    )
    assert logged_in.id == user.id
    assert access and refresh

    response = login_endpoint(
        LoginRequest(phone_number=user.phone_number, password="valid-password"),
        db,
    )
    assert response["user_id"] == user.id
    assert response["phone_number"] == user.phone_number
    assert response["token_type"] == "bearer"
    assert response["access_token"] and response["refresh_token"]

    for phone, password in (
        (user.phone_number, "incorrect-password"),
        ("+2348000000099", "valid-password"),
    ):
        with pytest.raises(HTTPException) as error:
            auth_service.login_user(db, phone, password)
        assert error.value.status_code == 401
        assert error.value.detail == "Invalid phone number or password."


def test_registration_creates_wallet_and_consumes_verification_token(db, monkeypatch):
    token = _verified_registration(db, monkeypatch)
    user = auth_service.create_user(
        db, "+234 (800) 000-0001", "secure-password", token
    )
    wallet = db.query(Wallet).filter(Wallet.user_id == user.id).one()
    verification = db.query(OTPVerification).one()
    assert user.phone_number == "+2348000000001"
    assert wallet.currency == "NGN" and wallet.balance_kobo == 0
    assert verification.consumed_at is not None
    with pytest.raises(HTTPException):
        auth_service.create_user(db, user.phone_number, "another-password", token)


def test_multibyte_password_over_bcrypt_byte_limit_is_a_validation_error(db, monkeypatch):
    token = _verified_registration(db, monkeypatch)
    with pytest.raises(HTTPException) as error:
        auth_service.create_user(db, "+2348000000001", "é" * 40, token)
    assert error.value.status_code == 422
    assert db.query(User).count() == 0


def test_otp_expiry_attempt_limit_and_one_time_verification(db, monkeypatch):
    sms = _Sms()
    monkeypatch.setattr(auth_service.settings, "OTP_DEMO_REGISTRATION_MODE", False)
    monkeypatch.setattr(auth_service.settings, "OTP_TEST_MODE", False)
    monkeypatch.setattr(auth_service, "generate_otp", lambda: "123456")
    monkeypatch.setattr(auth_service, "get_sms_provider", lambda: sms)
    auth_service.request_otp(db, "+2348000000001", "registration")
    otp = db.query(OTPVerification).one()
    with pytest.raises(HTTPException) as cooldown:
        auth_service.request_otp(db, "+2348000000001", "registration")
    assert cooldown.value.status_code == 429
    otp.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    with pytest.raises(HTTPException, match="OTP has expired"):
        auth_service.verify_otp(db, otp.phone_number, otp.purpose, sms.last_code)
    assert otp.consumed_at is not None

    auth_service.request_otp(db, "+2348000000002", "registration")
    otp = db.query(OTPVerification).filter_by(phone_number="+2348000000002").one()
    for _ in range(otp.max_attempts):
        with pytest.raises(HTTPException):
            auth_service.verify_otp(db, otp.phone_number, otp.purpose, "000000")
    assert otp.consumed_at is not None
    with pytest.raises(HTTPException):
        auth_service.verify_otp(db, otp.phone_number, otp.purpose, sms.last_code)

    monkeypatch.setattr(auth_service.settings, "OTP_RESEND_COOLDOWN_SECONDS", 0)
    auth_service.request_otp(db, "+2348000000003", "registration")
    code = sms.last_code
    old_token, _ = auth_service.verify_otp(db, "+2348000000003", "registration", code)
    with pytest.raises(HTTPException, match="already been used"):
        auth_service.verify_otp(db, "+2348000000003", "registration", code)
    auth_service.request_otp(db, "+2348000000003", "registration")
    with pytest.raises(HTTPException, match="Invalid verification token"):
        auth_service.create_user(
            db, "+2348000000003", "secure-password", old_token
        )


def test_reset_revokes_sessions_and_refresh_rotation_logout(db):
    user = User(
        phone_number="+2348000000001",
        password_hash=hash_password("old-password"),
        is_active=True,
    )
    db.add(user)
    db.flush()
    old_token = "old-refresh-token"
    new_token = "another-session-token"
    reset = OTPVerification(
        phone_number=user.phone_number,
        purpose="password_reset",
        code_hash="unused",
        attempts=0,
        max_attempts=5,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        verified_at=datetime.now(timezone.utc),
        verification_token_hash=hash_token("reset-token"),
        verification_token_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db.add_all([
        reset,
        RefreshToken(user_id=user.id, token_hash=hash_token(old_token), expires_at=datetime.now(timezone.utc) + timedelta(days=2)),
        RefreshToken(user_id=user.id, token_hash=hash_token(new_token), expires_at=datetime.now(timezone.utc) + timedelta(days=2)),
    ])
    db.commit()

    rotated_user, access, replacement = auth_service.refresh_session(db, old_token)
    assert rotated_user.id == user.id and access and replacement
    old_row = db.query(RefreshToken).filter_by(token_hash=hash_token(old_token)).one()
    assert old_row.revoked_at is not None
    auth_service.logout(db, replacement)
    replacement_row = db.query(RefreshToken).filter_by(token_hash=hash_token(replacement)).one()
    assert replacement_row.revoked_at is not None

    auth_service.confirm_password_reset(db, user.phone_number, "reset-token", "new-password")
    assert verify_password("new-password", user.password_hash)
    assert all(row.revoked_at is not None for row in db.query(RefreshToken).filter_by(user_id=user.id))
    with pytest.raises(HTTPException):
        auth_service.refresh_session(db, new_token)


def test_demo_otp_is_returned_only_in_explicit_development_registration(db, monkeypatch):
    monkeypatch.setattr(settings, "OTP_DEMO_REGISTRATION_MODE", True)
    monkeypatch.setattr(settings, "OTP_TEST_MODE", False)
    monkeypatch.setattr(settings, "OTP_TEST_CODE", "654321")

    demo_code = auth_service.request_otp(
        db, "+2348000000004", "registration"
    )

    assert demo_code == "654321"
    challenge = db.query(OTPVerification).filter_by(
        phone_number="+2348000000004", purpose="registration"
    ).one()
    assert challenge.is_demo is True
    verification_token, _ = auth_service.verify_otp(
        db, "+2348000000004", "registration", demo_code
    )
    monkeypatch.setattr(settings, "OTP_DEMO_REGISTRATION_MODE", False)
    created = auth_service.create_user(
        db, "+2348000000004", "StrongPassword123!", verification_token
    )
    assert created.is_phone_verified is False

    with pytest.raises(HTTPException) as reset_error:
        auth_service.request_otp(db, "+2348000000004", "password_reset")
    assert reset_error.value.status_code == 503


def test_demo_otp_cannot_be_enabled_when_debug_is_disabled():
    with pytest.raises(ValidationError, match="OTP_DEMO_REGISTRATION_MODE"):
        Settings(
            DATABASE_URL="sqlite://",
            JWT_SECRET_KEY="test-only-secret",
            DEBUG=False,
            OTP_DEMO_REGISTRATION_MODE=True,
        )


def test_test_otp_cannot_be_enabled_when_debug_is_disabled():
    with pytest.raises(ValidationError, match="OTP_TEST_MODE"):
        Settings(
            DATABASE_URL="sqlite://",
            JWT_SECRET_KEY="test-only-secret",
            DEBUG=False,
            OTP_TEST_MODE=True,
            OTP_TEST_KEY="private-test-key",
        )


def test_internal_test_otp_does_not_mark_phone_verified(db, monkeypatch):
    monkeypatch.setattr(settings, "OTP_TEST_MODE", True)
    monkeypatch.setattr(settings, "OTP_TEST_KEY", "private-test-key")
    monkeypatch.setattr(settings, "OTP_TEST_CODE", "123456")
    monkeypatch.setattr(settings, "OTP_DEMO_REGISTRATION_MODE", False)

    assert auth_service.request_otp(
        db, "+2348000000006", "registration", test_key="private-test-key"
    ) is None
    challenge = db.query(OTPVerification).filter_by(
        phone_number="+2348000000006", purpose="registration"
    ).one()
    assert challenge.is_demo is True
    token, _ = auth_service.verify_otp(
        db,
        "+2348000000006",
        "registration",
        "123456",
        test_key="private-test-key",
    )
    created = auth_service.create_user(
        db, "+2348000000006", "StrongPassword123!", token
    )
    assert created.is_phone_verified is False


def test_unconfigured_console_sms_fails_without_logging_the_otp(db, monkeypatch, caplog):
    monkeypatch.setattr(settings, "OTP_DEMO_REGISTRATION_MODE", False)
    monkeypatch.setattr(settings, "OTP_TEST_MODE", False)
    monkeypatch.setattr(auth_service, "get_sms_provider", ConsoleSMSProvider)

    with pytest.raises(HTTPException) as unavailable:
        auth_service.request_otp(db, "+2348000000005", "registration")

    assert unavailable.value.status_code == 503
    assert db.query(OTPVerification).filter_by(
        phone_number="+2348000000005", consumed_at=None
    ).count() == 0
    assert not caplog.records
