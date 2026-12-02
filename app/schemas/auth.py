
from pydantic import BaseModel, Field, EmailStr


class RequestOTPRequest(BaseModel):
    phone_number: str = Field(min_length=7, max_length=20)
    purpose: str = Field(pattern="^(registration|password_reset)$")


class RequestOTPResponse(BaseModel):
    message: str
    expires_in_seconds: int
    demo_otp: str | None = None


class VerifyOTPRequest(BaseModel):
    phone_number: str = Field(min_length=7, max_length=20)
    purpose: str = Field(pattern="^(registration|password_reset)$")
    code: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )


class VerifyOTPResponse(BaseModel):
    message: str
    verification_token: str
    expires_in_seconds: int


class RegisterRequest(BaseModel):
    phone_number: str = Field(min_length=7, max_length=20)
    email: EmailStr | None = None
    password: str = Field(min_length=8, max_length=72)
    verification_token: str
    referral_code: str | None = Field(
        default=None,
        min_length=4,
        max_length=24,
    )


class LoginRequest(BaseModel):
    phone_number: str = Field(min_length=7, max_length=20)
    password: str = Field(min_length=8, max_length=72)


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class PasswordResetConfirmRequest(BaseModel):
    phone_number: str = Field(min_length=7, max_length=20)
    reset_token: str
    new_password: str = Field(min_length=8, max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: int
    phone_number: str


class UserResponse(BaseModel):
    id: int
    phone_number: str
    email: EmailStr | None = None
    is_active: bool
    is_phone_verified: bool
    role_customer: bool
    role_tailor: bool
    is_admin: bool = False

    model_config = {
        "from_attributes": True,
    }


class WalletSummaryResponse(BaseModel):
    wallet_number: str
    currency: str
    balance_kobo: int

    @property
    def balance_naira(self) -> float:
        return self.balance_kobo / 100

    model_config = {"from_attributes": True}


class UpdateEmailRequest(BaseModel):
    email: EmailStr
