from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.marketplace import Order, Product
from app.models.messaging import Conversation, ConversationMessage, Notification
from app.models.seller_marketplace import SellerApplication
from app.models.user import User
from app.models.wallet_transaction import WalletTransaction
from app.models.wallet import Wallet
from app.models.tailor import Tailor, TailorReview
from app.models.engagement import AIDesign, AIGarmentVideoJob, Subscription
from app.models.platform import AdminAuditLog, AIGenerationBatch, Referral, ReferralAward
from app.models.commission import CommissionRecord, CommissionLedgerEntry, CommissionSettlement
from app.models.financial_ledger import FinancialRefund
from app.models.provider_finance import ProviderReceivable
from app.schemas.platform import PlatformConfig
from app.services.platform_service import audit_admin_action, get_platform_config, save_platform_config
from app.services.commission_service import apply_refund_adjustment, create_settlement, reject_settlement
from app.services.provider_payout_service import initiate_settlement_transfer, verify_settlement_transfer
from app.services.financial_reconciliation_service import financial_reconciliation_report
from app.schemas.refunds import RefundRejectionIn
from app.schemas.provider_finance import ReceivableReview
from app.services.refund_service import approve_refund, reconcile_paystack_refund, reject_refund

router = APIRouter()


def _admin(user: User) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access required.")


class UserStateUpdate(BaseModel):
    is_active: bool


class CommissionRefundAdjustment(BaseModel):
    refund_gross_kobo: int = Field(gt=0, le=100_000_000_000)
    idempotency_key: str = Field(min_length=8, max_length=160)


class CommissionSettlementCreate(BaseModel):
    provider_type: str = Field(pattern="^(seller|tailor)$")
    provider_user_id: int = Field(gt=0)
    amount_kobo: int = Field(gt=0, le=100_000_000_000)
    idempotency_key: str = Field(min_length=8, max_length=160)
    notes: str | None = Field(default=None, max_length=500)


class SettlementRejection(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.get("/dashboard")
def admin_dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    recent_messages = db.query(ConversationMessage).join(Conversation).filter(Conversation.conversation_type == "support").order_by(ConversationMessage.created_at.desc()).limit(10).all()
    recent_orders = db.query(Order).order_by(Order.updated_at.desc()).limit(10).all()
    activities = [
        {"type": "support_message", "title": "New support message", "conversation_id": row.conversation_id, "created_at": row.created_at}
        for row in recent_messages
    ] + [
        {"type": "order_update", "title": f"Order {row.order_number} · {row.status}", "order_id": row.id, "created_at": row.updated_at}
        for row in recent_orders
    ]
    activities.sort(key=lambda event: event["created_at"], reverse=True)
    return {
        "total_customers": db.query(User.id).filter(User.role_customer.is_(True), User.is_admin.is_(False)).count(),
        "total_users": db.query(User.id).count(),
        "total_tailors": db.query(Tailor.id).count(),
        "approved_tailors": db.query(Tailor.id).filter(Tailor.is_active.is_(True)).count(),
        "approved_sellers": db.query(func.count(func.distinct(SellerApplication.user_id))).filter(SellerApplication.status == "approved").scalar() or 0,
        "pending_seller_applications": db.query(SellerApplication.id).filter(SellerApplication.status == "pending").count(),
        "total_products": db.query(Product.id).count(),
        "total_orders": db.query(Order.id).count(),
        "total_subscriptions": db.query(Subscription.id).count(),
        "active_subscriptions": db.query(Subscription.id).filter(Subscription.status == "active").count(),
        "ai_generations": db.query(AIDesign.id).count(),
        "video_generation_jobs": db.query(AIGarmentVideoJob.id).count(),
        "ai_generation_charges_kobo": db.query(func.coalesce(func.sum(AIGenerationBatch.charged_kobo), 0)).filter(AIGenerationBatch.status == "completed").scalar() or 0,
        "pending_referrals": db.query(Referral.id).filter(Referral.status == "pending").count(),
        "available_referral_awards": db.query(ReferralAward.id).filter(ReferralAward.status == "available").count(),
        "wallet_transactions": db.query(WalletTransaction.id).count(),
        "pending_support_conversations": db.query(Conversation.id).filter(Conversation.conversation_type == "support", Conversation.status == "open").count(),
        "unread_support_messages": db.query(Notification.id).filter(Notification.user_id == user.id, Notification.event_type == "new_message", Notification.is_read.is_(False)).count(),
        "recent_activity": activities[:20],
    }


@router.get("/users")
def list_users(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), q: str | None = Query(None, max_length=120), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    query = db.query(User)
    if q:
        term = f"%{q.strip()}%"
        query = query.filter((User.phone_number.ilike(term)) | (User.email.ilike(term)))
    rows = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "phone_number": row.phone_number, "email": row.email, "is_active": row.is_active,
             "is_phone_verified": row.is_phone_verified, "role_customer": row.role_customer,
             "role_tailor": row.role_tailor, "is_admin": row.is_admin, "created_at": row.created_at} for row in rows]


@router.patch("/users/{user_id}")
def update_user_state(user_id: int, payload: UserStateUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    if user_id == user.id and not payload.is_active:
        raise HTTPException(status_code=409, detail="Administrators cannot deactivate their own account.")
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    target.is_active = payload.is_active
    if not payload.is_active:
        from app.models.refresh_token import RefreshToken
        from datetime import datetime, timezone
        db.query(RefreshToken).filter(RefreshToken.user_id == target.id, RefreshToken.revoked_at.is_(None)).update(
            {RefreshToken.revoked_at: datetime.now(timezone.utc)}, synchronize_session=False)
    audit_admin_action(db, user.id, "user.activated" if payload.is_active else "user.deactivated", "user", target.id)
    db.commit()
    return {"id": target.id, "is_active": target.is_active}


@router.get("/wallet-transactions")
def list_wallet_transactions(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(WalletTransaction).order_by(WalletTransaction.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "user_id": row.user_id, "wallet_id": row.wallet_id, "reference": row.reference,
             "transaction_type": row.transaction_type, "status": row.status, "amount_kobo": row.amount_kobo,
             "description": row.description, "created_at": row.created_at} for row in rows]


@router.get("/subscriptions")
def list_all_subscriptions(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(Subscription).order_by(Subscription.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "user_id": row.user_id, "plan_id": row.plan_id, "reference": row.reference,
             "status": row.status, "amount_kobo": row.amount_kobo, "currency": row.currency,
             "starts_at": row.starts_at, "ends_at": row.ends_at, "created_at": row.created_at} for row in rows]


@router.get("/ai-generations")
def list_ai_generations(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(AIGenerationBatch).order_by(AIGenerationBatch.created_at.desc()).offset(offset).limit(limit).all()
    return {"total_images": db.query(AIDesign.id).count(),
            "total_charged_kobo": db.query(func.coalesce(func.sum(AIGenerationBatch.charged_kobo), 0)).filter(AIGenerationBatch.status == "completed").scalar() or 0,
            "batches": [{"id": row.id, "user_id": row.user_id, "status": row.status,
                         "generated_count": row.generated_count, "charged_kobo": row.charged_kobo,
                         "created_at": row.created_at} for row in rows]}


@router.get("/video-generation-jobs")
def list_video_jobs(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(AIGarmentVideoJob).order_by(AIGarmentVideoJob.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "job_reference": row.job_reference, "user_id": row.user_id,
        "design_id": row.design_id, "status": row.status, "progress": row.progress,
        "provider": row.provider, "failure_code": row.failure_code, "created_at": row.created_at} for row in rows]


@router.get("/tailor-reviews")
def list_tailor_reviews(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(TailorReview).order_by(TailorReview.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": r.id, "tailor_id": r.tailor_id, "customer_id": r.customer_id,
        "tailoring_request_id": r.tailoring_request_id, "rating": r.rating, "body": r.body,
        "created_at": r.created_at} for r in rows]


@router.get("/referrals")
def list_referrals(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(Referral).order_by(Referral.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "referrer_user_id": row.referrer_user_id, "referred_user_id": row.referred_user_id,
             "status": row.status, "eligibility_event": row.eligibility_event,
             "created_at": row.created_at, "qualified_at": row.qualified_at} for row in rows]


@router.get("/platform-config")
def read_platform_config(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    return get_platform_config(db)


@router.put("/platform-config")
def update_platform_config(payload: PlatformConfig, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    config = save_platform_config(db, payload, user.id)
    audit_admin_action(db, user.id, "platform.config.updated", "platform_config", details={"keys": ["ai_billing", "referral_program", "commission_program"]})
    db.commit()
    return config


@router.get("/commissions")
def commission_report(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(CommissionRecord).order_by(CommissionRecord.created_at.desc()).offset(offset).limit(limit).all()
    reconciliation = financial_reconciliation_report(db)
    account_balances = reconciliation["account_balances_kobo"]
    return {
        "expected_kobo": db.query(func.coalesce(func.sum(CommissionRecord.commission_kobo - CommissionRecord.refunded_commission_kobo), 0)).scalar() or 0,
        # Accounting recognition is not a bank deposit. Paystack settlement/bank
        # cash has not been reconciled, so collected cash remains zero here.
        "collected_kobo": 0,
        "pending_commission_kobo": account_balances.get("platform_pending_commission", 0),
        "earned_commission_kobo": account_balances.get("platform_earned_commission", 0),
        "available_platform_funds_ledger_kobo": account_balances.get("platform_earned_commission", 0),
        "verified_platform_bank_receipts_kobo": 0,
        "verified_provider_payouts_kobo": db.query(func.coalesce(func.sum(CommissionSettlement.amount_kobo), 0)).filter(CommissionSettlement.status == "settled").scalar() or 0,
        "pending_provider_liabilities_kobo": sum(v for k, v in account_balances.items() if k.startswith("provider_pending_earnings:")),
        "available_provider_liabilities_kobo": sum(v for k, v in account_balances.items() if k.startswith("provider_available_earnings:")),
        "settlement_liabilities_kobo": sum(v for k, v in account_balances.items() if k.startswith("settlement_liability:")),
        "refund_liability_kobo": account_balances.get("customer_refund_liability", 0),
        "provider_recovery_receivable_kobo": -account_balances.get("provider_recovery_receivable", 0),
        "outstanding_provider_receivables_kobo": db.query(func.coalesce(func.sum(ProviderReceivable.outstanding_amount_kobo), 0)).filter(ProviderReceivable.status.in_(("pending_review", "approved", "disputed"))).scalar() or 0,
        "reconciliation_issue_count": len(reconciliation["issue_codes"]) + len(reconciliation["wallet_discrepancies"]),
        "records": [{"id": r.id, "source_type": r.source_type, "source_id": r.source_id, "provider_type": r.provider_type,
            "provider_user_id": r.provider_user_id, "gross_kobo": r.gross_kobo, "rate_bps": r.rate_bps,
            "commission_kobo": r.commission_kobo, "refunded_commission_kobo": r.refunded_commission_kobo,
            "fee_policy": r.fee_policy, "collection_enabled": r.collection_enabled, "status": r.status,
            "created_at": r.created_at} for r in rows],
    }


@router.get("/financial-reconciliation")
def financial_reconciliation(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    return financial_reconciliation_report(db)


@router.get("/commission-settlements")
def commission_settlements(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(CommissionSettlement).order_by(CommissionSettlement.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": r.id, "provider_type": r.provider_type, "provider_user_id": r.provider_user_id,
        "amount_kobo": r.amount_kobo, "status": r.status, "reference": r.reference, "notes": r.notes,
        "created_at": r.created_at, "settled_at": r.settled_at} for r in rows]


@router.post("/commission-settlements", status_code=201)
def create_commission_settlement(payload: CommissionSettlementCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = create_settlement(db, provider_type=payload.provider_type, provider_user_id=payload.provider_user_id,
        amount_kobo=payload.amount_kobo, idempotency_key=payload.idempotency_key, created_by=user.id, notes=payload.notes)
    audit_admin_action(db, user.id, "commission.settlement.created", "commission_settlement", row.id,
        {"provider_type": row.provider_type, "provider_user_id": row.provider_user_id, "amount_kobo": row.amount_kobo})
    db.commit()
    return {"id": row.id, "provider_type": row.provider_type, "provider_user_id": row.provider_user_id,
        "amount_kobo": row.amount_kobo, "status": row.status, "idempotency_key": row.idempotency_key}


@router.post("/commission-settlements/{settlement_id}/approve")
def approve_commission_settlement(settlement_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = initiate_settlement_transfer(db, settlement_id)
    audit_admin_action(db, user.id, "provider.settlement.approved", "commission_settlement", row.id,
        {"amount_kobo": row.amount_kobo, "transfer_reference": row.reference, "status": row.status})
    db.commit()
    return {"id": row.id, "status": row.status, "amount_kobo": row.amount_kobo,
        "transfer_reference": row.reference, "transfer_status": row.transfer_status}


@router.post("/commission-settlements/{settlement_id}/verify-transfer")
def verify_commission_settlement_transfer(settlement_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = verify_settlement_transfer(db, settlement_id)
    audit_admin_action(db, user.id, "provider.settlement.verified", "commission_settlement", row.id,
        {"amount_kobo": row.amount_kobo, "status": row.status, "transfer_status": row.transfer_status})
    db.commit()
    return {"id": row.id, "status": row.status, "transfer_status": row.transfer_status,
        "amount_kobo": row.amount_kobo, "settled_at": row.settled_at}


@router.post("/commission-settlements/{settlement_id}/reject")
def reject_commission_settlement(settlement_id: int, payload: SettlementRejection, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = reject_settlement(db, settlement_id, admin_id=user.id, reason=payload.reason)
    audit_admin_action(db, user.id, "provider.settlement.rejected", "commission_settlement", row.id,
        {"amount_kobo": row.amount_kobo, "reason": payload.reason})
    db.commit()
    return {"id": row.id, "status": row.status, "amount_kobo": row.amount_kobo, "funds_released_to_available_balance": True}


@router.get("/refunds")
def list_refund_requests(status_filter: str | None = Query(default=None, alias="status", pattern="^(requested|approved|provider_pending|succeeded|failed|rejected)$"),
                         offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    query = db.query(FinancialRefund)
    if status_filter:
        query = query.filter(FinancialRefund.status == status_filter)
    rows = query.order_by(FinancialRefund.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "reference": row.reference, "source_type": row.source_type,
        "source_id": row.source_id, "customer_id": row.customer_id, "provider_user_id": row.provider_user_id,
        "payment_method": row.payment_method, "amount_kobo": row.amount_kobo, "reason": row.reason,
        "status": row.status, "provider_status": row.provider_status,
        "created_at": row.created_at, "completed_at": row.completed_at} for row in rows]


@router.post("/refunds/{refund_id}/approve")
def approve_refund_request(refund_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = db.query(FinancialRefund).filter_by(id=refund_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Refund request not found.")
    row = approve_refund(db, row, admin_id=user.id)
    audit_admin_action(db, user.id, "financial.refund.approved", "financial_refund", row.id,
        {"amount_kobo": row.amount_kobo, "status": row.status, "payment_method": row.payment_method})
    db.commit()
    return {"id": row.id, "reference": row.reference, "amount_kobo": row.amount_kobo,
        "status": row.status, "provider_status": row.provider_status,
        "customer_credited": row.status == "succeeded" and row.payment_method == "wallet",
        "external_refund_confirmed": row.status == "succeeded" and row.payment_method == "paystack"}


@router.post("/refunds/{refund_id}/reject")
def reject_refund_request(refund_id: int, payload: RefundRejectionIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = db.query(FinancialRefund).filter_by(id=refund_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Refund request not found.")
    row = reject_refund(db, row, admin_id=user.id, reason=payload.reason)
    audit_admin_action(db, user.id, "financial.refund.rejected", "financial_refund", row.id,
        {"amount_kobo": row.amount_kobo, "reason": payload.reason})
    db.commit()
    return {"id": row.id, "status": row.status}


@router.post("/refunds/{refund_id}/reconcile")
def reconcile_refund_request(refund_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = db.query(FinancialRefund).filter_by(id=refund_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Refund request not found.")
    row = reconcile_paystack_refund(db, row, admin_id=user.id)
    audit_admin_action(db, user.id, "financial.refund.reconciled", "financial_refund", row.id,
        {"amount_kobo": row.amount_kobo, "status": row.status, "provider_status": row.provider_status})
    db.commit()
    return {"id": row.id, "reference": row.reference, "status": row.status, "provider_status": row.provider_status}


@router.post("/commissions/{commission_id}/refund-adjustments")
def commission_refund(commission_id: int, payload: CommissionRefundAdjustment, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    # This legacy endpoint used to alter commission figures without issuing a
    # customer refund. Refuse that accounting-only mutation until a verified
    # payment refund workflow has completed.
    raise HTTPException(status_code=409, detail="Refund accounting changes are allowed only after a verified wallet or Paystack refund. No refund was issued.")


@router.get("/audit-logs")
def list_audit_logs(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    return db.query(AdminAuditLog).order_by(AdminAuditLog.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/provider-receivables")
def provider_receivables(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(ProviderReceivable).order_by(ProviderReceivable.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "provider_user_id": row.provider_user_id, "source_type": row.source_type,
        "source_id": row.source_id, "original_amount_kobo": row.original_amount_kobo,
        "outstanding_amount_kobo": row.outstanding_amount_kobo, "status": row.status,
        "review_note": row.review_note, "created_at": row.created_at} for row in rows]


@router.post("/provider-receivables/{receivable_id}/review")
def review_provider_receivable(receivable_id: int, payload: ReceivableReview,
                               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    row = db.query(ProviderReceivable).filter_by(id=receivable_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Provider receivable not found.")
    if row.status not in {"pending_review", "disputed", "approved"}:
        raise HTTPException(409, "This receivable is no longer reviewable.")
    row.status = "approved" if payload.approve_recovery else "disputed"
    row.reviewed_by = user.id
    row.review_note = payload.reason.strip()
    audit_admin_action(db, user.id, "provider.receivable.reviewed", "provider_receivable", row.id,
        {"approve_recovery": payload.approve_recovery, "outstanding_amount_kobo": row.outstanding_amount_kobo})
    db.commit()
    return {"id": row.id, "status": row.status, "outstanding_amount_kobo": row.outstanding_amount_kobo}
