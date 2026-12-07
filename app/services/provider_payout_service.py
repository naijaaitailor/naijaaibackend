import hashlib
import json
import secrets
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commission import CommissionSettlement
from app.models.provider_finance import ProviderBankAccount, ProviderPayoutEvent
from app.services.financial_ledger_service import post_balanced_transaction
from app.services.paystack_service import paystack_request


def _require_transfers() -> None:
    key = settings.PAYSTACK_SECRET_KEY or ""
    if not settings.PAYSTACK_TRANSFERS_ENABLED:
        raise HTTPException(503, "Provider transfers are disabled by configuration.")
    if not settings.DEBUG and not settings.PAYSTACK_LIVE_TRANSFERS_ENABLED:
        raise HTTPException(503, "Live provider transfers are disabled by configuration.")
    if settings.DEBUG and not key.startswith("sk_test_"):
        raise HTTPException(503, "Development transfers require Paystack test credentials.")
    if not key.startswith(("sk_test_", "sk_live_")):
        raise HTTPException(503, "A valid Paystack secret key is not configured.")


def initiate_settlement_transfer(db: Session, settlement_id: int) -> CommissionSettlement:
    _require_transfers()
    row = db.query(CommissionSettlement).filter_by(id=settlement_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Settlement request not found.")
    if row.status in {"initiating", "transfer_pending", "settled", "failed", "reversed"}:
        return row
    if row.status != "pending":
        raise HTTPException(409, "Only a pending settlement can be transferred.")
    bank = db.query(ProviderBankAccount).filter_by(user_id=row.provider_user_id, status="verified").first()
    if bank is None:
        raise HTTPException(409, "A verified settlement bank account is required.")
    row.bank_account_id = bank.id
    row.reference = row.reference or f"natxfer_{secrets.token_hex(16)}"
    row.status = "initiating"
    row.transfer_status = "initiating"
    # Persist the deterministic reference before the network call. A timeout must
    # be reconciled using that reference; it must never cause a second transfer.
    db.commit()
    try:
        result = paystack_request("POST", "/transfer", payload={
            "source": "balance", "amount": row.amount_kobo,
            "recipient": bank.recipient_code, "reason": f"Naija AI Tailor settlement {row.id}",
            "reference": row.reference,
        })
    except Exception:
        db.rollback()
        row = db.query(CommissionSettlement).filter_by(id=settlement_id).first()
        if row and row.status == "initiating":
            row.status = "transfer_pending"
            row.transfer_status = "unknown"
            row.failure_reason = "Provider response was inconclusive; reconcile by transfer reference."
            db.commit()
        raise
    row = db.query(CommissionSettlement).filter_by(id=settlement_id).with_for_update().one()
    row.paystack_transfer_id = int(result["id"]) if result.get("id") is not None else None
    row.transfer_code = str(result["transfer_code"])[:120] if result.get("transfer_code") else None
    row.transfer_status = str(result.get("status") or "pending").lower()[:32]
    row.status = "transfer_pending"
    row.failure_reason = None
    db.commit()
    return row


def apply_verified_transfer_state(db: Session, *, event: str, data: dict) -> CommissionSettlement:
    event_status = event.removeprefix("transfer.").lower()
    if event_status not in {"success", "failed", "reversed"}:
        raise HTTPException(422, "Unsupported Paystack transfer state.")
    reference = str(data.get("reference") or "").strip()
    if not reference:
        raise HTTPException(422, "Transfer reference is missing.")
    row = db.query(CommissionSettlement).filter_by(reference=reference).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Transfer does not match an approved settlement.")
    try:
        amount = int(data.get("amount", -1))
    except (TypeError, ValueError):
        amount = -1
    if amount != row.amount_kobo or str(data.get("currency") or "NGN").upper() != "NGN":
        raise HTTPException(409, "Transfer amount or currency does not match the reserved settlement.")
    fingerprint = hashlib.sha256(json.dumps(
        {"event": event, "reference": reference, "id": data.get("id"), "amount": amount,
         "status": data.get("status")}, sort_keys=True, separators=(",", ":"), default=str
    ).encode()).hexdigest()
    prior = db.query(ProviderPayoutEvent).filter_by(event_fingerprint=fingerprint).first()
    if prior:
        return row
    event_row = ProviderPayoutEvent(settlement_id=row.id, event_type=event, transfer_reference=reference,
        event_fingerprint=fingerprint, amount_kobo=amount)
    try:
        with db.begin_nested():
            db.add(event_row)
            db.flush()
    except IntegrityError:
        return row

    from app.services.financial_ledger_service import account_balance_kobo
    from app.services.financial_ledger_service import post_balanced_transaction as post
    amount = row.amount_kobo
    if event_status == "success":
        if row.status in {"settled", "reversed", "failed"}:
            db.flush()
            return row
        if row.status not in {"initiating", "transfer_pending"}:
            raise HTTPException(409, "Settlement is not awaiting a provider transfer.")
        if account_balance_kobo(db, "settlement_liability", row.provider_user_id) < amount:
            raise HTTPException(409, "Reserved settlement liability is insufficient.")
        post(db, reference=f"settlement:{row.id}:paid", idempotency_key=f"settlement:{row.id}:paid",
            source_type="provider_settlement", source_id=row.id, description="Verified Paystack provider payout", postings=[
                {"account_code": "settlement_liability", "owner_user_id": row.provider_user_id, "debit_kobo": amount},
                {"account_code": "paystack_clearing", "credit_kobo": amount},
            ], metadata={"provider_reference": reference})
        row.status = "settled"
        row.settled_at = datetime.now(timezone.utc)
    elif event_status == "failed":
        if row.status == "settled":
            raise HTTPException(409, "A completed payout cannot transition directly to failed.")
        if row.status == "reversed":
            return row
        if row.status in {"initiating", "transfer_pending"}:
            post(db, reference=f"settlement:{row.id}:failed-release", idempotency_key=f"settlement:{row.id}:failed-release",
                source_type="provider_settlement", source_id=row.id, description="Release failed Paystack payout reservation", postings=[
                    {"account_code": "settlement_liability", "owner_user_id": row.provider_user_id, "debit_kobo": amount},
                    {"account_code": "provider_available_earnings", "owner_user_id": row.provider_user_id, "credit_kobo": amount},
                ], metadata={"provider_reference": reference})
        row.status = "failed"
        row.failure_reason = str(data.get("failure_reason") or data.get("failures") or "Transfer failed")[:500]
    else:
        if row.status == "settled":
            post(db, reference=f"settlement:{row.id}:reversed", idempotency_key=f"settlement:{row.id}:reversed",
                source_type="provider_settlement", source_id=row.id, description="Restore provider earnings after Paystack reversal", postings=[
                    {"account_code": "paystack_clearing", "debit_kobo": amount},
                    {"account_code": "provider_available_earnings", "credit_kobo": amount, "owner_user_id": row.provider_user_id},
                ], metadata={"provider_reference": reference})
        elif row.status in {"initiating", "transfer_pending"}:
            post(db, reference=f"settlement:{row.id}:reversed-release", idempotency_key=f"settlement:{row.id}:reversed-release",
                source_type="provider_settlement", source_id=row.id, description="Release reversed Paystack payout reservation", postings=[
                    {"account_code": "settlement_liability", "owner_user_id": row.provider_user_id, "debit_kobo": amount},
                    {"account_code": "provider_available_earnings", "owner_user_id": row.provider_user_id, "credit_kobo": amount},
                ], metadata={"provider_reference": reference})
        row.status = "reversed"
        row.failure_reason = "Paystack reversed the transfer; funds returned to available earnings."
    row.transfer_status = event_status
    if data.get("id") is not None:
        row.paystack_transfer_id = int(data["id"])
    db.flush()
    return row


def verify_settlement_transfer(db: Session, settlement_id: int) -> CommissionSettlement:
    row = db.query(CommissionSettlement).filter_by(id=settlement_id).with_for_update().first()
    if row is None or not row.reference:
        raise HTTPException(404, "Settlement transfer reference not found.")
    result = paystack_request("GET", f"/transfer/verify/{row.reference}")
    state = str(result.get("status") or "").lower()
    if state in {"success", "failed", "reversed"}:
        row = apply_verified_transfer_state(db, event=f"transfer.{state}", data=result)
    db.commit()
    return row
