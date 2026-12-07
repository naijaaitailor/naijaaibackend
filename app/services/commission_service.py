from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.commission import CommissionLedgerEntry, CommissionRecord, CommissionSettlement
from app.models.user import User
from app.services.platform_service import get_platform_config


def calculate_commission_kobo(gross_kobo: int, rate_bps: int) -> int:
    if gross_kobo < 0 or not 0 <= rate_bps <= 10_000:
        raise ValueError("Gross amount and commission rate are outside their valid range.")
    # Integer half-up rounding avoids float drift for NGN minor units.
    return (gross_kobo * rate_bps + 5_000) // 10_000


def snapshot_order_commission(db: Session, order) -> CommissionRecord:
    existing = db.query(CommissionRecord).filter_by(source_type="marketplace_order", source_id=order.id).with_for_update().first()
    if existing:
        return existing
    config = get_platform_config(db)["commission_program"]
    gross_kobo = int(round(float(order.subtotal) * 100))
    rate_bps = int(config["seller_rate_bps"])
    record = CommissionRecord(
        source_type="marketplace_order", source_id=order.id, provider_type="seller",
        provider_user_id=order.seller_id, gross_kobo=gross_kobo, rate_bps=rate_bps,
        commission_kobo=calculate_commission_kobo(gross_kobo, rate_bps),
        fee_policy=config["fee_policy"], collection_enabled=False,
        # Freeze the policy with the order; payment confirmation never reprices it.
        status="pending_payment", snapshot={"order_number": order.order_number, "currency": order.currency, "rate_bps": rate_bps},
    )
    try:
        with db.begin_nested():
            db.add(record)
            db.flush()
            db.add(CommissionLedgerEntry(
                commission_id=record.id, entry_type="expected", amount_kobo=record.commission_kobo,
                idempotency_key=f"expected:marketplace_order:{order.id}",
                details={"collection_enabled": False, "note": "Expected commission snapshot; no funds collected."},
            ))
            db.flush()
        return record
    except IntegrityError:
        return db.query(CommissionRecord).filter_by(source_type="marketplace_order", source_id=order.id).first()


def snapshot_tailoring_commission(db: Session, request, quotation, tailor_user_id: int) -> CommissionRecord:
    source_id = quotation.id
    existing = db.query(CommissionRecord).filter_by(source_type="tailoring_quotation", source_id=source_id).with_for_update().first()
    if existing:
        return existing
    config = get_platform_config(db)["commission_program"]
    rate_bps = int(config["tailor_rate_bps"])
    record = CommissionRecord(source_type="tailoring_quotation", source_id=source_id,
        provider_type="tailor", provider_user_id=tailor_user_id, gross_kobo=quotation.amount_kobo,
        rate_bps=rate_bps, commission_kobo=calculate_commission_kobo(quotation.amount_kobo, rate_bps),
        fee_policy=config["fee_policy"], collection_enabled=False,
        status="pending_payment", snapshot={"request_number": request.request_number, "quotation_id": source_id,
                                         "currency": quotation.currency, "rate_bps": rate_bps})
    with db.begin_nested():
        db.add(record)
        db.flush()
        db.add(CommissionLedgerEntry(commission_id=record.id, entry_type="expected", amount_kobo=record.commission_kobo,
            idempotency_key=f"expected:tailoring_quotation:{source_id}",
            details={"collection_enabled": False, "note": "Expected commission snapshot; no funds collected."}))
        db.flush()
    return record


def apply_refund_adjustment(db: Session, commission_id: int, refund_gross_kobo: int, idempotency_key: str) -> CommissionRecord:
    if refund_gross_kobo <= 0 or not idempotency_key or len(idempotency_key) > 160:
        raise HTTPException(422, "A positive refund amount and valid idempotency key are required.")
    replay = db.query(CommissionLedgerEntry).filter_by(idempotency_key=idempotency_key).first()
    if replay:
        if replay.commission_id != commission_id:
            raise HTTPException(409, "Refund idempotency key belongs to another commission record.")
        return db.query(CommissionRecord).filter_by(id=replay.commission_id).first()
    record = db.query(CommissionRecord).filter_by(id=commission_id).with_for_update().first()
    if record is None:
        raise HTTPException(404, "Commission record not found.")
    if record.status == "pending_payment":
        raise HTTPException(409, "A commission adjustment requires a confirmed financial refund.")
    if record.refunded_gross_kobo + refund_gross_kobo > record.gross_kobo:
        raise HTTPException(409, "Refund exceeds the remaining refundable order amount.")
    new_refunded_gross = record.refunded_gross_kobo + refund_gross_kobo
    # Ensure partial adjustments sum to the original amount on a full refund.
    target_reversal = record.commission_kobo if new_refunded_gross == record.gross_kobo else calculate_commission_kobo(new_refunded_gross, record.rate_bps)
    adjustment = target_reversal - record.refunded_commission_kobo
    record.refunded_gross_kobo = new_refunded_gross
    record.refunded_commission_kobo = target_reversal
    record.status = "refunded" if new_refunded_gross == record.gross_kobo else "partially_refunded"
    db.add(CommissionLedgerEntry(commission_id=record.id, entry_type="refund_adjustment", amount_kobo=-adjustment,
        idempotency_key=idempotency_key, details={"refund_gross_kobo": refund_gross_kobo}))
    db.flush()
    return record


def create_settlement(db: Session, *, provider_type: str, provider_user_id: int, amount_kobo: int, idempotency_key: str, created_by: int, notes: str | None = None) -> CommissionSettlement:
    if provider_type not in {"seller", "tailor"} or amount_kobo <= 0 or not idempotency_key or len(idempotency_key) > 160:
        raise HTTPException(422, "Valid provider, positive amount and idempotency key are required.")
    existing = db.query(CommissionSettlement).filter_by(idempotency_key=idempotency_key).first()
    if existing:
        if (existing.provider_type, existing.provider_user_id, existing.amount_kobo) != (provider_type, provider_user_id, amount_kobo):
            raise HTTPException(409, "Idempotency key was already used for a different settlement.")
        return existing
    # Serialize all withdrawal reservations for this provider before checking
    # the available ledger balance. A request reserves funds but never transfers.
    if db.query(User.id).filter_by(id=provider_user_id).with_for_update().first() is None:
        raise HTTPException(404, "Settlement provider account not found.")
    from app.services.financial_ledger_service import account_balance_kobo, post_balanced_transaction
    available = account_balance_kobo(db, "provider_available_earnings", provider_user_id)
    if amount_kobo > available:
        raise HTTPException(409, "Settlement amount exceeds available provider earnings.")
    row = CommissionSettlement(provider_type=provider_type, provider_user_id=provider_user_id,
        amount_kobo=amount_kobo, idempotency_key=idempotency_key, created_by=created_by, notes=notes)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
            post_balanced_transaction(db, reference=f"settlement:{row.id}:reserve",
                idempotency_key=f"settlement:{row.id}:reserve", source_type="provider_settlement",
                source_id=row.id, description="Reserve provider earnings for settlement request", postings=[
                    {"account_code": "provider_available_earnings", "owner_user_id": provider_user_id, "debit_kobo": amount_kobo},
                    {"account_code": "settlement_liability", "owner_user_id": provider_user_id, "credit_kobo": amount_kobo},
                ])
        return row
    except IntegrityError:
        existing = db.query(CommissionSettlement).filter_by(idempotency_key=idempotency_key).first()
        if existing and (existing.provider_type, existing.provider_user_id, existing.amount_kobo) == (provider_type, provider_user_id, amount_kobo):
            return existing
        raise HTTPException(409, "Idempotency key was already used for a different settlement.")


def reject_settlement(db: Session, settlement_id: int, *, admin_id: int, reason: str) -> CommissionSettlement:
    row = db.query(CommissionSettlement).filter_by(id=settlement_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Settlement request not found.")
    if row.status == "rejected":
        return row
    if row.status != "pending":
        raise HTTPException(409, "Only a pending settlement request can be rejected.")
    from app.services.financial_ledger_service import post_balanced_transaction
    post_balanced_transaction(db, reference=f"settlement:{row.id}:release",
        idempotency_key=f"settlement:{row.id}:release", source_type="provider_settlement",
        source_id=row.id, description="Release rejected settlement reservation", postings=[
            {"account_code": "settlement_liability", "owner_user_id": row.provider_user_id, "debit_kobo": row.amount_kobo},
            {"account_code": "provider_available_earnings", "owner_user_id": row.provider_user_id, "credit_kobo": row.amount_kobo},
        ], metadata={"rejected_by": admin_id, "reason": reason[:500]})
    row.status = "rejected"
    db.flush()
    return row


def approve_settlement(db: Session, settlement_id: int) -> CommissionSettlement:
    row = db.query(CommissionSettlement).filter_by(id=settlement_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Settlement request not found.")
    if row.status == "approved":
        return row
    if row.status != "pending":
        raise HTTPException(409, "Only a pending settlement request can be approved.")
    # Approval reserves the liability; it does not mean a bank transfer occurred.
    row.status = "approved"
    db.flush()
    return row


def mark_commission_paid(db: Session, *, source_type: str, source_id: int) -> CommissionRecord | None:
    """Mark a snapshotted source as paid without implying commission collection."""
    record = db.query(CommissionRecord).filter_by(source_type=source_type, source_id=source_id).with_for_update().first()
    if record is not None and record.status == "pending_payment":
        record.status = "uncollected"
        db.flush()
    return record


def provider_earnings(db: Session, provider_user_id: int) -> dict:
    rows = db.query(CommissionRecord).filter_by(provider_user_id=provider_user_id).all()
    paid_rows = [r for r in rows if r.status in {"uncollected", "partially_refunded", "refunded"}]
    gross = sum(r.gross_kobo - r.refunded_gross_kobo for r in paid_rows)
    accrued = sum(r.commission_kobo - r.refunded_commission_kobo for r in paid_rows)
    from app.services.financial_ledger_service import account_balance_kobo
    pending = max(0, account_balance_kobo(db, "provider_pending_earnings", provider_user_id))
    available = max(0, account_balance_kobo(db, "provider_available_earnings", provider_user_id))
    return {"provider_user_id": provider_user_id, "gross_kobo": gross,
        "refunded_gross_kobo": sum(r.refunded_gross_kobo for r in rows),
        "pending_payment_gross_kobo": sum(r.gross_kobo for r in rows if r.status == "pending_payment"),
        "expected_commission_kobo": accrued,
        "refunded_commission_kobo": sum(r.refunded_commission_kobo for r in rows),
        "pending_earnings_kobo": pending,
        "available_earnings_kobo": available,
        # Retain paid legacy gross in the exception/reconciliation figure until
        # it has matching ledger postings; never silently present it as available.
        "unsettled_gross_kobo": max(pending + available, gross if not pending and not available else 0),
        "settlement_status": "ledger_pending" if pending or available else "no_released_earnings"}
