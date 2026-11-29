from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.orders import OrderOut


class MarketplaceCheckoutInitialize(BaseModel):
    delivery_address: str = Field(min_length=5, max_length=2000)
    email: EmailStr | None = None


class MarketplaceWalletCheckout(BaseModel):
    delivery_address: str = Field(min_length=5, max_length=2000)


class MarketplaceCheckoutVerify(BaseModel):
    reference: str = Field(min_length=8, max_length=80)


class MarketplaceCheckoutSellerQuote(BaseModel):
    seller_id: int
    seller_name: str
    item_count: int
    subtotal_kobo: int
    subtotal_naira: str


class MarketplaceCheckoutQuote(BaseModel):
    amount_kobo: int
    amount_naira: str
    currency: str = "NGN"
    delivery_fee_kobo: int = 0
    sellers: list[MarketplaceCheckoutSellerQuote]
    active_checkout: MarketplaceCheckoutOut | None = None


class MarketplaceCheckoutOut(BaseModel):
    id: int
    reference: str
    amount_kobo: int
    amount_naira: str
    currency: str
    payment_method: str
    status: str
    authorization_url: str | None = None
    access_code: str | None = None
    expires_at: datetime
    paid_at: datetime | None = None
    orders: list[OrderOut] = Field(default_factory=list)
MarketplaceCheckoutQuote.model_rebuild()
