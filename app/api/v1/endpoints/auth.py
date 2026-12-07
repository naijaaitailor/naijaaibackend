
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    status,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import enforce_subject_limit
from app.dependencies.auth import get_current_user

from app.models.user import User
from app.models.wallet import Wallet
from app.models.tailor import Tailor
from app.models.seller_marketplace import SellerApplication

from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    PasswordResetConfirmRequest,
    RefreshTokenRequest,
    RegisterRequest,
    RequestOTPRequest,
    RequestOTPResponse,
    TokenResponse,
    UpdateEmailRequest,
    UserResponse,
    VerifyOTPRequest,
    VerifyOTPResponse,
)

from app.services.auth_service import (
    confirm_password_reset,
    create_user,
    issue_tokens,
    login_user,
    logout,
    refresh_session,
    request_otp,
    verify_otp,
    normalize_phone,
)

router = APIRouter()


# ============================================================
# TOKEN RESPONSE BUILDER
# ============================================================

def build_token_response(
    db: Session,
    user: User,
    access_token: str,
    refresh_token: str,
) -> dict:
    wallet = (
        db.query(Wallet)
        .filter(Wallet.user_id == user.id)
        .first()
    )

    if wallet is None:
        raise RuntimeError(
            f"Wallet is missing for user ID {user.id}"
        )

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user_id": user.id,
        "phone_number": user.phone_number,
        "wallet_number": wallet.wallet_number,
        "currency": wallet.currency,
        "balance_kobo": wallet.balance_kobo,
    }


# ============================================================
# OTP REQUEST
# ============================================================

@router.post(
    "/request-otp",
    response_model=RequestOTPResponse,
)
def request_otp_endpoint(
    payload: RequestOTPRequest,
    otp_test_key: str | None = Header(
        default=None,
        alias="X-OTP-Test-Key",
    ),
    db: Session = Depends(get_db),
):
    """
    Request an OTP for registration or password reset.

    Demo registration:
        Returns demo_otp when OTP_DEMO_REGISTRATION_MODE=True.

    Normal operation:
        Sends OTP through the configured SMS provider.

    Password reset:
        Never returns demo_otp.
    """

    phone = normalize_phone(payload.phone_number)
    enforce_subject_limit("otp-request-phone", phone,
        limit=settings.RATE_LIMIT_OTP_REQUEST_PHONE_PER_HOUR, window_seconds=3600)
    demo_otp = request_otp(
        db=db,
        phone_number=phone,
        purpose=payload.purpose,
        test_key=otp_test_key,
    )

    # Only expose the OTP for explicitly enabled demo registration.
    if (
        settings.OTP_DEMO_REGISTRATION_MODE
        and payload.purpose == "registration"
    ):
        return RequestOTPResponse(
            message="Demo registration OTP generated successfully.",
            expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
            demo_otp=demo_otp,
        )

    return RequestOTPResponse(
        message="OTP sent successfully.",
        expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
        demo_otp=None,
    )


# ============================================================
# OTP VERIFICATION
# ============================================================

@router.post(
    "/verify-otp",
    response_model=VerifyOTPResponse,
)
def verify_otp_endpoint(
    payload: VerifyOTPRequest,
    otp_test_key: str | None = Header(
        default=None,
        alias="X-OTP-Test-Key",
    ),
    db: Session = Depends(get_db),
):
    phone = normalize_phone(payload.phone_number)
    enforce_subject_limit("otp-verify-phone", phone,
        limit=settings.RATE_LIMIT_OTP_VERIFY_PHONE_PER_15_MINUTES, window_seconds=900)
    verification_token, expires_in = verify_otp(
        db=db,
        phone_number=phone,
        purpose=payload.purpose,
        code=payload.code,
        test_key=otp_test_key,
    )

    return VerifyOTPResponse(
        message="OTP verified successfully.",
        verification_token=verification_token,
        expires_in_seconds=expires_in,
    )


# ============================================================
# USER REGISTRATION
# ============================================================

@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_db),
):
    enforce_subject_limit("registration-phone", normalize_phone(payload.phone_number),
        limit=settings.RATE_LIMIT_REGISTRATION_PHONE_PER_HOUR, window_seconds=3600)
    user = create_user(
        db=db,
        phone_number=payload.phone_number,
        password=payload.password,
        verification_token=payload.verification_token,
        email=str(payload.email).strip().lower()
        if payload.email
        else None,
        referral_code=payload.referral_code,
    )

    access_token, refresh_token = issue_tokens(db, user)

    return build_token_response(
        db=db,
        user=user,
        access_token=access_token,
        refresh_token=refresh_token,
    )


# ============================================================
# USER LOGIN
# ============================================================

@router.post("/login")
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
):
    enforce_subject_limit("login-phone", normalize_phone(payload.phone_number),
        limit=settings.RATE_LIMIT_LOGIN_PHONE_PER_15_MINUTES, window_seconds=900)
    user, access_token, refresh_token = login_user(
        db=db,
        phone_number=payload.phone_number,
        password=payload.password,
    )

    return build_token_response(
        db=db,
        user=user,
        access_token=access_token,
        refresh_token=refresh_token,
    )


# ============================================================
# REFRESH TOKEN
# ============================================================

@router.post("/refresh")
def refresh(
    payload: RefreshTokenRequest,
    db: Session = Depends(get_db),
):
    user, access_token, refresh_token = refresh_session(
        db=db,
        raw_refresh_token=payload.refresh_token,
    )

    return build_token_response(
        db=db,
        user=user,
        access_token=access_token,
        refresh_token=refresh_token,
    )


# ============================================================
# LOGOUT
# ============================================================

@router.post("/logout")
def logout_endpoint(
    payload: LogoutRequest,
    db: Session = Depends(get_db),
):
    logout(
        db=db,
        raw_refresh_token=payload.refresh_token,
    )

    return {
        "message": "Logged out successfully."
    }


# ============================================================
# PASSWORD RESET CONFIRMATION
# ============================================================

@router.post(
    "/password-reset/confirm",
    response_model=UserResponse,
)
def password_reset_confirm(
    payload: PasswordResetConfirmRequest,
    db: Session = Depends(get_db),
):
    enforce_subject_limit("password-reset-phone", normalize_phone(payload.phone_number),
        limit=settings.RATE_LIMIT_PASSWORD_RESET_PHONE_PER_15_MINUTES, window_seconds=900)
    return confirm_password_reset(
        db=db,
        phone_number=payload.phone_number,
        reset_token=payload.reset_token,
        new_password=payload.new_password,
    )


# ============================================================
# GET CURRENT USER PROFILE
# ============================================================

@router.get("/me")
def get_me(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    wallet = (
        db.query(Wallet)
        .filter(Wallet.user_id == current_user.id)
        .first()
    )

    seller_application = (
        db.query(SellerApplication)
        .filter(
            SellerApplication.user_id == current_user.id
        )
        .order_by(SellerApplication.id.desc())
        .first()
    )

    tailor_profile = (
        db.query(Tailor)
        .filter(Tailor.user_id == current_user.id)
        .first()
    )

    return {
        "id": current_user.id,
        "phone_number": current_user.phone_number,
        "email": current_user.email,
        "is_active": current_user.is_active,
        "is_phone_verified": current_user.is_phone_verified,
        "role_customer": current_user.role_customer,
        "role_tailor": current_user.role_tailor,
        "is_seller": bool(
            seller_application
            and seller_application.status == "approved"
        ),
        "seller_application_status": (
            seller_application.status
            if seller_application
            else None
        ),
        "is_tailor_approved": bool(
            tailor_profile and tailor_profile.is_active
        ),
        "is_admin": current_user.is_admin,
        "wallet": (
            {
                "wallet_number": wallet.wallet_number,
                "currency": wallet.currency,
                "balance_kobo": wallet.balance_kobo,
                "balance_naira": wallet.balance_kobo / 100,
            }
            if wallet
            else None
        ),
    }


# ============================================================
# UPDATE CURRENT USER EMAIL
# ============================================================

@router.put(
    "/me/email",
    response_model=UserResponse,
)
def update_my_email(
    payload: UpdateEmailRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    email = str(payload.email).strip().lower()

    existing = (
        db.query(User)
        .filter(
            User.email == email,
            User.id != current_user.id,
        )
        .first()
    )

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email address is already registered.",
        )

    current_user.email = email

    try:
        db.commit()
        db.refresh(current_user)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email address is already registered.",
        )

    return current_user
