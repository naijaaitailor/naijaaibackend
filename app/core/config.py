
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: Literal["development", "test", "production"] = "development"
    RAILWAY_ENVIRONMENT: str | None = None
    APP_NAME: str = "Naija AI Tailor API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"

    # Database
    DATABASE_URL: str

    # JWT authentication
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # OTP verification
    OTP_EXPIRE_MINUTES: int = 5
    OTP_MAX_ATTEMPTS: int = 5
    OTP_RESEND_COOLDOWN_SECONDS: int = 60

    # Temporary internal OTP testing mode
    # Requires the private X-OTP-Test-Key header.
    OTP_TEST_MODE: bool = False
    OTP_TEST_KEY: str | None = None
    OTP_TEST_CODE: str = "123456"

    # Temporary demo registration mode
    # Returns a demo OTP for registration only.
    # Must remain disabled in production.
    OTP_DEMO_REGISTRATION_MODE: bool = False

    # CORS
    CORS_ORIGINS: str = "*"
    FRONTEND_BASE_URL: str = "http://localhost:3000"

    # Paystack payments
    PAYSTACK_SECRET_KEY: str | None = None
    PAYSTACK_PUBLIC_KEY: str | None = None
    PAYSTACK_WEBHOOK_SECRETS: str | None = None
    PAYSTACK_BASE_URL: str = "https://api.paystack.co"
    PAYSTACK_CALLBACK_URL: str = (
        "http://127.0.0.1:8000/api/v1/wallets/verify"
    )
    PAYSTACK_WEBHOOK_TOLERANCE_SECONDS: int = Field(
        default=300,
        ge=1,
        le=3600,
    )
    # Transfers remain disabled until an administrator has approved activation.
    PAYSTACK_TRANSFERS_ENABLED: bool = False
    PAYSTACK_LIVE_PAYMENTS_ENABLED: bool = False
    PAYSTACK_LIVE_TRANSFERS_ENABLED: bool = False
    BANK_ACCOUNT_ENCRYPTION_KEY: str | None = None

    # Shared rate limiting. Production must use a shared Redis instance so
    # limits remain effective when Railway runs more than one API process.
    RATE_LIMIT_REDIS_URL: str | None = None
    REDIS_URL: str | None = None
    RATE_LIMIT_TRUST_PROXY_HEADERS: bool = False
    RATE_LIMIT_AUTH_IP_PER_MINUTE: int = Field(default=30, ge=1, le=600)
    RATE_LIMIT_FINANCIAL_PER_MINUTE: int = Field(default=30, ge=1, le=600)
    RATE_LIMIT_AI_GENERATION_PER_MINUTE: int = Field(default=3, ge=1, le=60)
    RATE_LIMIT_DESIGN_SHARE_PER_MINUTE: int = Field(default=10, ge=1, le=100)
    RATE_LIMIT_WEBHOOK_PER_MINUTE: int = Field(default=120, ge=1, le=2000)
    RATE_LIMIT_SUPPORT_PER_HOUR: int = Field(default=5, ge=1, le=100)
    RATE_LIMIT_LOGIN_PHONE_PER_15_MINUTES: int = Field(default=5, ge=1, le=100)
    RATE_LIMIT_REGISTRATION_PHONE_PER_HOUR: int = Field(default=5, ge=1, le=100)
    RATE_LIMIT_OTP_REQUEST_PHONE_PER_HOUR: int = Field(default=5, ge=1, le=100)
    RATE_LIMIT_OTP_VERIFY_PHONE_PER_15_MINUTES: int = Field(default=10, ge=1, le=100)
    RATE_LIMIT_PASSWORD_RESET_PHONE_PER_15_MINUTES: int = Field(default=5, ge=1, le=100)

    # All public assets live under PUBLIC_MEDIA_STORAGE_DIR. Confidential
    # generated/user uploads must use paths outside this directory.
    PUBLIC_MEDIA_STORAGE_DIR: Path = Path("media")
    PRODUCT_MEDIA_STORAGE_DIR: Path = Path("media/products")
    AI_DESIGN_STORAGE_DIR: Path = Path("private/ai-designs")
    AI_DESIGN_SHARE_TTL_SECONDS: int = Field(default=3600, ge=60, le=86_400)
    AI_VIDEO_STORAGE_DIR: Path = Path("private/ai-videos")
    AI_VIDEO_MAX_BYTES: int = Field(default=209_715_200, ge=1_048_576, le=1_073_741_824)

    # Marketplace checkout
    MARKETPLACE_CHECKOUT_RESERVATION_MINUTES: int = Field(
        default=20,
        ge=5,
        le=240,
    )
    MARKETPLACE_CHECKOUT_CALLBACK_URL: str | None = None

    # Wallet settings
    WALLET_CURRENCY: str = "NGN"
    WALLET_NUMBER_PREFIX: str = "82"
    WALLET_MIN_FUND_NAIRA: int = 100
    WALLET_MAX_FUND_NAIRA: int = 1_000_000

    # AI fabric-reference designs
    # Leave the API key unset to disable generation.
    OPENAI_API_KEY: str | None = None
    OPENAI_IMAGE_MODEL: str = "gpt-image-2.5-sunburst"
    AI_VIDEO_ENABLED: bool = False
    AI_VIDEO_ACTIVATION_APPROVED: bool = False
    AI_VIDEO_PROVIDER: str | None = None
    AI_VIDEO_MODEL: str | None = None
    RUNWAY_API_KEY: str | None = None
    RUNWAY_API_BASE_URL: str = "https://api.dev.runwayml.com"
    AI_VIDEO_DURATION_SECONDS: int = Field(default=5, ge=2, le=10)
    AI_VIDEO_COST_PER_SECOND_USD: float = Field(default=0.05, ge=0, le=100)
    AI_DESIGN_MAX_UPLOAD_BYTES: int = 20 * 1024 * 1024

    # Private chat attachments
    PRIVATE_MESSAGE_STORAGE_DIR: Path = Path(
        "private/message-attachments"
    )
    FAMILY_MEMBER_STORAGE_DIR: Path = Path(
        "private/family-profile-photos"
    )
    TAILOR_PORTFOLIO_STORAGE_DIR: Path = Path("private/tailor-portfolios")
    MESSAGE_ATTACHMENT_MAX_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=1024,
        le=50 * 1024 * 1024,
    )
    MESSAGE_AUDIO_MAX_BYTES: int = Field(default=20 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    MESSAGE_VIDEO_MAX_BYTES: int = Field(default=50 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    MESSAGE_RATE_LIMIT_PER_MINUTE: int = Field(
        default=30,
        ge=1,
        le=300,
    )
    WS_TICKET_TTL_SECONDS: int = Field(
        default=30,
        ge=5,
        le=120,
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    @model_validator(mode="after")
    def demo_otp_is_development_only(self):
        production = (
            self.ENVIRONMENT == "production"
            or (self.RAILWAY_ENVIRONMENT or "").strip().lower() == "production"
            or not self.DEBUG
        )
        public_root = self.PUBLIC_MEDIA_STORAGE_DIR.resolve()
        product_root = self.PRODUCT_MEDIA_STORAGE_DIR.resolve()
        if public_root != product_root and public_root not in product_root.parents:
            raise ValueError("PRODUCT_MEDIA_STORAGE_DIR must be inside PUBLIC_MEDIA_STORAGE_DIR.")
        for name, private_path in (
            ("AI_DESIGN_STORAGE_DIR", self.AI_DESIGN_STORAGE_DIR),
            ("AI_VIDEO_STORAGE_DIR", self.AI_VIDEO_STORAGE_DIR),
            ("FAMILY_MEMBER_STORAGE_DIR", self.FAMILY_MEMBER_STORAGE_DIR),
            ("PRIVATE_MESSAGE_STORAGE_DIR", self.PRIVATE_MESSAGE_STORAGE_DIR),
            ("TAILOR_PORTFOLIO_STORAGE_DIR", self.TAILOR_PORTFOLIO_STORAGE_DIR),
        ):
            resolved = private_path.resolve()
            if resolved == public_root or public_root in resolved.parents:
                raise ValueError(f"{name} must be outside PUBLIC_MEDIA_STORAGE_DIR.")
        if self.OTP_TEST_MODE and not self.DEBUG:
            raise ValueError(
                "OTP_TEST_MODE requires DEBUG=true and cannot be enabled in production."
            )
        if self.OTP_DEMO_REGISTRATION_MODE and not self.DEBUG:
            raise ValueError(
                "OTP_DEMO_REGISTRATION_MODE requires DEBUG=true and cannot be enabled in production."
            )
        if production and self.DEBUG:
            raise ValueError("Production requires DEBUG=false.")
        if production:
            if len(self.JWT_SECRET_KEY.encode("utf-8")) < 32 or _looks_like_placeholder(self.JWT_SECRET_KEY):
                raise ValueError("Production JWT_SECRET_KEY must contain at least 32 bytes.")
            if self.JWT_ALGORITHM not in {"HS256", "HS384", "HS512"}:
                raise ValueError("Production JWT_ALGORITHM must use a supported HMAC algorithm.")
            if (not self.BANK_ACCOUNT_ENCRYPTION_KEY or len(self.BANK_ACCOUNT_ENCRYPTION_KEY) < 32
                    or _looks_like_placeholder(self.BANK_ACCOUNT_ENCRYPTION_KEY)):
                raise ValueError("Production requires a dedicated BANK_ACCOUNT_ENCRYPTION_KEY of at least 32 characters.")
            if not (self.RATE_LIMIT_REDIS_URL or self.REDIS_URL):
                raise ValueError("Production requires RATE_LIMIT_REDIS_URL (or REDIS_URL) for shared rate limiting.")
            origins = [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]
            parsed_origins = [urlsplit(origin) for origin in origins]
            if (not origins or "*" in origins or any(
                parsed.scheme != "https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment
                or parsed.username or parsed.password
                for parsed in parsed_origins
            )):
                raise ValueError("Production CORS_ORIGINS must contain explicit HTTPS origins and cannot contain '*'.")
            frontend = urlsplit(self.FRONTEND_BASE_URL)
            if frontend.scheme != "https" or not frontend.netloc or _looks_like_placeholder(self.FRONTEND_BASE_URL):
                raise ValueError("Production FRONTEND_BASE_URL must be an explicit HTTPS URL.")
            rate_url = self.RATE_LIMIT_REDIS_URL or self.REDIS_URL or ""
            rate_target = urlsplit(rate_url)
            if rate_target.scheme not in {"redis", "rediss"} or not rate_target.hostname or _looks_like_placeholder(rate_url):
                raise ValueError("Production requires a valid Redis URL for shared rate limiting.")
            if self.PAYSTACK_LIVE_PAYMENTS_ENABLED:
                if not (self.PAYSTACK_SECRET_KEY or "").startswith("sk_live_"):
                    raise ValueError("Live Paystack payments require a live secret key.")
                if not (self.PAYSTACK_PUBLIC_KEY or "").startswith("pk_live_"):
                    raise ValueError("Live Paystack payments require a live public key.")
                if not self.PAYSTACK_WEBHOOK_SECRETS or "whsec_" not in self.PAYSTACK_WEBHOOK_SECRETS:
                    raise ValueError("Live Paystack payments require a dashboard webhook signing secret.")
            elif (self.PAYSTACK_SECRET_KEY or "").startswith("sk_live_") or (self.PAYSTACK_PUBLIC_KEY or "").startswith("pk_live_"):
                raise ValueError("Live Paystack credentials require PAYSTACK_LIVE_PAYMENTS_ENABLED=true.")
            if self.PAYSTACK_LIVE_TRANSFERS_ENABLED and not self.PAYSTACK_LIVE_PAYMENTS_ENABLED:
                raise ValueError("Live provider transfers require PAYSTACK_LIVE_PAYMENTS_ENABLED=true.")
        return self


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    return any(marker in lowered for marker in ("replace_with", "change_me", "your_secret", "example.invalid", "@host"))


settings = Settings()
