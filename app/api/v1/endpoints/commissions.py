from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.seller_marketplace import SellerApplication
from app.models.tailor import Tailor
from app.models.user import User
from app.models.commission import CommissionRecord, CommissionSettlement
from app.models.financial_ledger import FinancialRefund
from app.models.provider_finance import ProviderBankAccount, ProviderReceivable
from app.core.config import settings
from app.services.commission_service import create_settlement, provider_earnings

router = APIRouter()


class SettlementRequest(BaseModel):
    provider_type: str = Field(pattern="^(seller|tailor)$")
    amount_kobo: int = Field(gt=0, le=100_000_000_000)
    idempotency_key: str = Field(min_length=8, max_length=160)
    notes: str | None = Field(default=None, max_length=500)


@router.get("/me")
def my_commission_earnings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    approved_seller = db.query(SellerApplication.id).filter_by(user_id=user.id, status="approved").first()
    approved_tailor = db.query(Tailor.id).filter_by(user_id=user.id, is_active=True, approval_status="approved").first()
    if not approved_seller and not approved_tailor:
        raise HTTPException(403, "Approved seller or tailor profile required.")
    result = provider_earnings(db, user.id)
    result["provider_type"] = "seller_and_tailor" if approved_seller and approved_tailor else "seller" if approved_seller else "tailor"
    result["collection_enabled"] = False
    result["bank_transfer_enabled"] = bool(settings.PAYSTACK_TRANSFERS_ENABLED)
    bank = db.query(ProviderBankAccount).filter_by(user_id=user.id).first()
    receivables = db.query(ProviderReceivable).filter_by(provider_user_id=user.id).order_by(ProviderReceivable.created_at.desc()).limit(100).all()
    result["bank_account"] = {
        "account_name": bank.account_name, "bank_name": bank.bank_name,
        "account_number_masked": f"******{bank.account_number_last4}", "status": bank.status
    } if bank else None
    result["outstanding_receivables_kobo"] = sum(r.outstanding_amount_kobo for r in receivables if r.status in {"pending_review", "approved", "disputed"})
    result["commission_records"] = [{"id": r.id, "source_type": r.source_type, "source_id": r.source_id,
        "gross_kobo": r.gross_kobo, "rate_bps": r.rate_bps, "commission_kobo": r.commission_kobo,
        "refunded_gross_kobo": r.refunded_gross_kobo, "refunded_commission_kobo": r.refunded_commission_kobo,
        "status": r.status} for r in db.query(CommissionRecord).filter_by(provider_user_id=user.id).order_by(CommissionRecord.created_at.desc()).limit(100).all()]
    result["refund_history"] = [{"id": r.id, "reference": r.reference, "source_type": r.source_type,
        "amount_kobo": r.amount_kobo, "status": r.status, "provider_status": r.provider_status,
        "created_at": r.created_at, "completed_at": r.completed_at}
        for r in db.query(FinancialRefund).filter_by(provider_user_id=user.id).order_by(FinancialRefund.created_at.desc()).limit(100).all()]
    return result


@router.post("/settlements", status_code=201)
def request_settlement(payload: SettlementRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    seller = db.query(SellerApplication.id).filter_by(user_id=user.id, status="approved").first()
    tailor = db.query(Tailor.id).filter_by(user_id=user.id, is_active=True, approval_status="approved").first()
    if payload.provider_type == "seller" and not seller:
        raise HTTPException(403, "An approved seller profile is required.")
    if payload.provider_type == "tailor" and not tailor:
        raise HTTPException(403, "An approved tailor profile is required.")
    row = create_settlement(db, provider_type=payload.provider_type, provider_user_id=user.id,
        amount_kobo=payload.amount_kobo, idempotency_key=payload.idempotency_key,
        created_by=user.id, notes=payload.notes)
    db.commit()
    return {"id": row.id, "provider_type": row.provider_type, "amount_kobo": row.amount_kobo,
        "status": row.status, "bank_transfer_enabled": False,
        "message": "Earnings reserved for admin review. No bank transfer was sent."}


@router.get("/settlements")
def my_settlements(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(CommissionSettlement).filter_by(provider_user_id=user.id).order_by(CommissionSettlement.created_at.desc()).limit(100).all()
    return [{"id": row.id, "provider_type": row.provider_type, "amount_kobo": row.amount_kobo,
        "status": row.status, "reference": row.reference, "notes": row.notes,
        "transfer_status": row.transfer_status, "failure_reason": row.failure_reason,
        "created_at": row.created_at, "settled_at": row.settled_at,
        "receipt": {"reference": row.reference, "amount_kobo": row.amount_kobo, "settled_at": row.settled_at}
            if row.status == "settled" else None}
        for row in rows]
