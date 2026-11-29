
import secrets
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction


def naira_to_kobo(amount: Decimal) -> int:
    """Convert a naira amount to integer kobo."""
    normalized = amount.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    return int(normalized * 100)


def kobo_to_naira(amount_kobo: int) -> Decimal:
    return (Decimal(amount_kobo) / Decimal("100")).quantize(
        Decimal("0.01")
    )


def generate_wallet_number(db: Session) -> str:
    for _ in range(20):
        number = "82" + "".join(
            str(secrets.randbelow(10)) for _ in range(10)
        )

        exists = (
            db.query(Wallet.id)
            .filter(Wallet.wallet_number == number)
            .first()
        )

        if not exists:
            return number

    raise RuntimeError("Could not generate a unique wallet number.")


def create_wallet(db: Session, user_id: int) -> Wallet:
    existing = (
        db.query(Wallet)
        .filter(Wallet.user_id == user_id)
        .first()
    )

    if existing:
        return existing

    wallet = Wallet(
        user_id=user_id,
        wallet_number=generate_wallet_number(db),
        currency="NGN",
        balance_kobo=0,
    )

    db.add(wallet)
    db.flush()
    return wallet


def get_user_wallet(db: Session, user_id: int) -> Wallet:
    wallet = (
        db.query(Wallet)
        .filter(Wallet.user_id == user_id)
        .first()
    )

    if not wallet:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found for this user.",
        )

    return wallet


def debit_wallet(
    db: Session,
    *,
    user_id: int,
    amount_kobo: int,
    description: str,
    reference: str | None = None,
) -> WalletTransaction:
    """
    Debit a wallet and record the transaction atomically.

    Call this inside the request transaction. The caller must commit
    on success and roll back on failure.
    """
    if amount_kobo <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Payment amount must be greater than zero.",
        )

    if not reference:
        reference = "NATPAY_" + secrets.token_urlsafe(24)

    existing = (
        db.query(WalletTransaction)
        .filter(WalletTransaction.reference == reference)
        .first()
    )

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This transaction reference has already been used.",
        )

    wallet = (
        db.query(Wallet)
        .filter(Wallet.user_id == user_id)
        .with_for_update()
        .first()
    )

    if not wallet:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found.",
        )

    if wallet.balance_kobo < amount_kobo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Insufficient wallet balance.",
        )

    wallet.balance_kobo -= amount_kobo

    transaction = WalletTransaction(
        wallet_id=wallet.id,
        user_id=user_id,
        reference=reference,
        transaction_type="payment",
        status="success",
        amount_kobo=amount_kobo,
        description=description,
    )

    db.add(transaction)

    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transaction reference already exists.",
        )

    return transaction
