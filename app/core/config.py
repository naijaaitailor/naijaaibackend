
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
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
    PAYSTACK_BASE_URL: str = "https://api.paystack.co"
    PAYSTACK_CALLBACK_URL: str = (
        "http://127.0.0.1:8000/api/v1/wallets/verify"
    )
    PAYSTACK_WEBHOOK_TOLERANCE_SECONDS: int = Field(
        default=300,
        ge=1,
        le=3600,
    )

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
    AI_DESIGN_STORAGE_DIR: Path = Path("media/ai-designs")
    AI_DESIGN_MAX_UPLOAD_BYTES: int = 20 * 1024 * 1024

    # Private chat attachments
    PRIVATE_MESSAGE_STORAGE_DIR: Path = Path(
        "private/message-attachments"
    )
    MESSAGE_ATTACHMENT_MAX_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=1024,
        le=50 * 1024 * 1024,
    )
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


settings = Settings()
