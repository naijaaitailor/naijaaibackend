
import json
import secrets
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.user import User
from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction
from app.services.wallet_service import (
    debit_wallet,
    get_user_wallet,
    kobo_to_naira,
    naira_to_kobo,
)
from app.schemas.wallet import (
    FundWalletRequest,
    WalletPaymentRequest,
)
from app.services.paystack_service import paystack_request, require_paystack_key, verify_paystack_signature

router = APIRouter()


def transaction_response(tx: WalletTransaction) -> dict[str, Any]:
    return {
        "id": tx.id,
        "reference": tx.reference,
        "transaction_type": tx.transaction_type,
        "status": tx.status,
        "amount_kobo": tx.amount_kobo,
        "amount_naira": str(kobo_to_naira(tx.amount_kobo)),
        "description": tx.description,
        "created_at": (
            tx.created_at.isoformat()
            if tx.created_at
            else None
        ),
    }


def credit_verified_paystack_transaction(
    db: Session,
    reference: str,
    paystack_data: dict[str, Any],
) -> dict[str, Any]:
    """
    Credit a pending funding transaction once, after verifying
    Paystack's successful payment status, amount, reference and currency.
    """
    tx = (
        db.query(WalletTransaction)
        .filter(WalletTransaction.reference == reference)
        .with_for_update()
        .first()
    )

    if tx is None or tx.transaction_type != "funding":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Funding transaction not found.",
        )

    if paystack_data.get("reference") != reference:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payment reference does not match.",
        )

    if str(paystack_data.get("currency", "")).upper() != "NGN":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payment currency does not match NGN.",
        )

    if int(paystack_data.get("amount", -1)) != tx.amount_kobo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payment amount does not match the funding request.",
        )

    if paystack_data.get("status") != "success":
        if tx.status == "pending":
            tx.status = "failed"
            db.commit()

        return {
            "reference": reference,
            "status": tx.status,
            "message": "Payment has not succeeded.",
        }

    if tx.status == "success":
        # Idempotency: a repeat verification cannot credit twice.
        return {
            "reference": reference,
            "status": "success",
            "message": "Payment was already credited.",
        }

    if tx.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This funding transaction is no longer pending.",
        )

    wallet = (
        db.query(Wallet)
        .filter(Wallet.id == tx.wallet_id)
        .with_for_update()
        .first()
    )

    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found.",
        )

    wallet.balance_kobo += tx.amount_kobo
    tx.status = "success"
    tx.extra_data = {
        **(tx.extra_data or {}),
        "paystack_status": "success",
        "channel": paystack_data.get("channel"),
        "paid_at": paystack_data.get("paid_at"),
    }

    from app.services.financial_ledger_service import record_wallet_funding
    record_wallet_funding(db, reference=reference, transaction_id=tx.id,
        owner_user_id=tx.user_id, amount_kobo=tx.amount_kobo)
    from app.services.financial_ledger_service import record_paystack_processing_fee
    fee_kobo = int(paystack_data.get("fees") or 0)
    if fee_kobo < 0 or fee_kobo > tx.amount_kobo:
        raise HTTPException(409, "Paystack fee does not reconcile to the verified funding amount.")
    record_paystack_processing_fee(db, reference=reference, source_type="wallet_funding",
        source_id=tx.id, fee_kobo=fee_kobo)

    db.commit()

    return {
        "reference": reference,
        "status": "success",
        "credited_kobo": tx.amount_kobo,
        "credited_naira": str(kobo_to_naira(tx.amount_kobo)),
        "balance_kobo": wallet.balance_kobo,
        "balance_naira": str(kobo_to_naira(wallet.balance_kobo)),
    }


@router.get("/me")
def wallet_balance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    wallet = get_user_wallet(db, current_user.id)

    return {
        "wallet_number": wallet.wallet_number,
        "currency": wallet.currency,
        "balance_kobo": wallet.balance_kobo,
        "balance_naira": str(kobo_to_naira(wallet.balance_kobo)),
    }


@router.post("/fund", status_code=status.HTTP_201_CREATED)
def fund_wallet(
    payload: FundWalletRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    amount_kobo = naira_to_kobo(payload.amount)
    minimum = settings.WALLET_MIN_FUND_NAIRA * 100
    maximum = settings.WALLET_MAX_FUND_NAIRA * 100

    if amount_kobo < minimum or amount_kobo > maximum:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Funding amount must be between "
                f"NGN {settings.WALLET_MIN_FUND_NAIRA} and "
                f"NGN {settings.WALLET_MAX_FUND_NAIRA}."
            ),
        )

    wallet = get_user_wallet(db, current_user.id)
    reference = "NATFUND_" + secrets.token_hex(16)

    tx = WalletTransaction(
        wallet_id=wallet.id,
        user_id=current_user.id,
        reference=reference,
        transaction_type="funding",
        status="pending",
        amount_kobo=amount_kobo,
        description="Wallet funding via Paystack",
        extra_data={"provider": "paystack"},
    )

    db.add(tx)
    db.commit()

    try:
        paystack_data = paystack_request(
            "POST",
            "/transaction/initialize",
            payload={
                "email": payload.email,
                "amount": amount_kobo,
                "currency": "NGN",
                "reference": reference,
                "callback_url": (
                    f"{settings.PAYSTACK_CALLBACK_URL.rstrip('/')}/"
                    f"{reference}"
                ),
                "metadata": {
                    "user_id": current_user.id,
                    "wallet_id": wallet.id,
                    "purpose": "naija_ai_tailor_wallet_funding",
                },
            },
        )
    except HTTPException:
        tx.status = "failed"
        db.commit()
        raise

    authorization_url = paystack_data.get("authorization_url")
    if not authorization_url:
        tx.status = "failed"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Paystack did not return a checkout URL.",
        )

    tx.extra_data = {
        **(tx.extra_data or {}),
        "authorization_url": authorization_url,
        "access_code": paystack_data.get("access_code"),
    }
    db.commit()

    return {
        "reference": reference,
        "authorization_url": authorization_url,
        "access_code": paystack_data.get("access_code"),
        "amount_kobo": amount_kobo,
        "amount_naira": str(kobo_to_naira(amount_kobo)),
        "currency": "NGN",
        "status": "pending",
    }


@router.get("/verify/{reference}")
def verify_funding(
    reference: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    tx = (
        db.query(WalletTransaction)
        .filter(
            WalletTransaction.reference == reference,
            WalletTransaction.user_id == current_user.id,
            WalletTransaction.transaction_type == "funding",
        )
        .first()
    )

    if tx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Funding transaction not found.",
        )

    if tx.status == "success":
        wallet = get_user_wallet(db, current_user.id)
        return {
            "reference": reference,
            "status": "success",
            "message": "Payment was already credited.",
            "balance_kobo": wallet.balance_kobo,
            "balance_naira": str(kobo_to_naira(wallet.balance_kobo)),
        }

    paystack_data = paystack_request(
        "GET",
        f"/transaction/verify/{reference}",
    )

    return credit_verified_paystack_transaction(
        db,
        reference,
        paystack_data,
    )


@router.post("/pay")
def pay_from_wallet(
    payload: WalletPaymentRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    amount_kobo = naira_to_kobo(payload.amount)

    try:
        tx = debit_wallet(
            db,
            user_id=current_user.id,
            amount_kobo=amount_kobo,
            description=payload.description,
            reference=payload.reference,
        )
        from app.services.financial_ledger_service import record_wallet_expense
        record_wallet_expense(db, reference=tx.reference, source_type="wallet_payment",
            source_id=tx.id, owner_user_id=current_user.id, amount_kobo=tx.amount_kobo,
            revenue_account="unallocated_wallet_payment_clearing",
            description="Wallet payment awaiting linked order allocation")
        db.commit()
        db.refresh(tx)
    except Exception:
        db.rollback()
        raise

    wallet = get_user_wallet(db, current_user.id)

    return {
        "message": "Wallet payment successful.",
        "transaction": transaction_response(tx),
        "balance_kobo": wallet.balance_kobo,
        "balance_naira": str(kobo_to_naira(wallet.balance_kobo)),
    }


@router.get("/transactions")
def wallet_transactions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(WalletTransaction).filter(
        WalletTransaction.user_id == current_user.id
    )

    total = query.count()

    items = (
        query.order_by(WalletTransaction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return {
        "items": [transaction_response(tx) for tx in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/webhook")
async def paystack_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    signature = request.headers.get("paystack-signature", "")
    legacy_signature = request.headers.get("x-paystack-signature", "")

    if not verify_paystack_signature(raw_body, signature, legacy_signature=legacy_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Paystack webhook signature.",
        )

    try:
        event = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook JSON.",
        ) from exc

    event_name = str(event.get("event", ""))
    if event_name.startswith("transfer."):
        try:
            from app.services.provider_payout_service import apply_verified_transfer_state
            row = apply_verified_transfer_state(db, event=event_name, data=event.get("data") or {})
            db.commit()
            return {"received": True, "processed": True, "settlement_id": row.id, "status": row.status}
        except Exception:
            db.rollback()
            raise
    if event_name.startswith("refund."):
        try:
            from app.services.refund_service import apply_paystack_refund_event
            refund = apply_paystack_refund_event(db, event=event_name, data=event.get("data") or {})
            db.commit()
            return {"received": True, "processed": True, "refund_id": refund.id, "status": refund.status}
        except Exception:
            db.rollback()
            raise
    if event_name != "charge.success":
        return {"received": True, "processed": False}

    data = event.get("data") or {}
    reference = data.get("reference")

    if not reference:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payment reference is missing.",
        )

    # Do not trust the webhook payload alone for crediting.
    # Verify directly with Paystack before changing the balance.
    verified_data = paystack_request(
        "GET",
        f"/transaction/verify/{reference}",
    )

    try:
        from app.models.marketplace_checkout import MarketplaceCheckout
        from app.services.marketplace_checkout_service import apply_verified_marketplace_payment

        marketplace_checkout = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.reference == reference).first()
        if marketplace_checkout is not None:
            result = apply_verified_marketplace_payment(db, reference=reference, data=verified_data)
        else:
            result = credit_verified_paystack_transaction(db, reference, verified_data)
    except Exception:
        db.rollback()
        raise

    return {
        "received": True,
        "processed": True,
        "result": result,
    }
