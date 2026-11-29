from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.user import User
from app.schemas.marketplace_checkout import (
    MarketplaceCheckoutInitialize,
    MarketplaceCheckoutOut,
    MarketplaceCheckoutQuote,
    MarketplaceCheckoutVerify,
    MarketplaceWalletCheckout,
)
from app.services.marketplace_checkout_service import (
    get_checkout,
    initialize_paystack_checkout,
    pay_with_wallet,
    quote_cart,
    verify_paystack_checkout,
)

router = APIRouter()


def _key(value: str) -> str:
    value = value.strip()
    if len(value) < 8:
        raise HTTPException(status_code=422, detail="Idempotency-Key must contain at least eight characters.")
    return value


@router.get("/quote", response_model=MarketplaceCheckoutQuote)
def checkout_quote(db: Session = Depends(get_db), customer: User = Depends(get_current_user)):
    if customer.is_admin:
        raise HTTPException(status_code=403, detail="Administrator accounts cannot place marketplace orders.")
    return quote_cart(db, customer)


@router.post("/initialize", response_model=MarketplaceCheckoutOut, status_code=status.HTTP_201_CREATED)
def initialize_checkout(
    payload: MarketplaceCheckoutInitialize,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80),
    db: Session = Depends(get_db),
    customer: User = Depends(get_current_user),
):
    if customer.is_admin:
        raise HTTPException(status_code=403, detail="Administrator accounts cannot place marketplace orders.")
    result = initialize_paystack_checkout(db, customer, delivery_address=payload.delivery_address, email=str(payload.email) if payload.email else None, idempotency_key=_key(idempotency_key))
    return result


@router.post("/verify", response_model=MarketplaceCheckoutOut)
def verify_checkout(
    payload: MarketplaceCheckoutVerify,
    db: Session = Depends(get_db),
    customer: User = Depends(get_current_user),
):
    return verify_paystack_checkout(db, reference=payload.reference, customer_id=customer.id)


@router.post("/wallet", response_model=MarketplaceCheckoutOut, status_code=status.HTTP_201_CREATED)
def checkout_with_wallet(
    payload: MarketplaceWalletCheckout,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80),
    db: Session = Depends(get_db),
    customer: User = Depends(get_current_user),
):
    if customer.is_admin:
        raise HTTPException(status_code=403, detail="Administrator accounts cannot place marketplace orders.")
    return pay_with_wallet(db, customer, delivery_address=payload.delivery_address, idempotency_key=_key(idempotency_key))


@router.get("/{reference}", response_model=MarketplaceCheckoutOut)
def checkout_status(reference: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return get_checkout(db, reference, customer_id=None if user.is_admin else user.id)
