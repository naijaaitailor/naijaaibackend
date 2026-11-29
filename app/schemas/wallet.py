
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class WalletResponse(BaseModel):
    wallet_number: str
    currency: str
    balance_kobo: int
    balance_naira: Decimal

    model_config = ConfigDict(from_attributes=True)


class FundWalletRequest(BaseModel):
    amount: Decimal = Field(
        gt=0,
        le=1_000_000,
        decimal_places=2,
        description="Amount to fund in Nigerian naira",
    )
    email: str = Field(min_length=5, max_length=254)


class FundWalletResponse(BaseModel):
    reference: str
    authorization_url: str
    access_code: str | None = None
    amount_kobo: int
    currency: str = "NGN"
    status: Literal["pending"] = "pending"


class WalletPaymentRequest(BaseModel):
    amount: Decimal = Field(
        gt=0,
        le=1_000_000,
        decimal_places=2,
    )
    description: str = Field(min_length=3, max_length=255)
    reference: str | None = Field(default=None, max_length=100)


class WalletTransactionResponse(BaseModel):
    id: int
    reference: str
    transaction_type: str
    status: str
    amount_kobo: int
    amount_naira: Decimal
    description: str | None = None
    created_at: str


class WalletTransactionListResponse(BaseModel):
    items: list[WalletTransactionResponse]
    total: int
    page: int
    page_size: int
