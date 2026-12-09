from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload
from pydantic import BaseModel, Field

from app.core.database import get_db
from app.core.admin_permissions import ADMIN_ROLES, admin_role, has_admin_permission, require_admin
from app.dependencies.auth import get_current_user
from app.models.marketplace import Category, Order, OrderItem, OrderStatusEvent, Product
from app.models.messaging import Conversation, ConversationMessage, Notification
from app.models.seller_marketplace import SellerApplication
from app.models.user import User
from app.models.wallet_transaction import WalletTransaction
from app.models.wallet import Wallet
from app.models.tailor import Tailor, TailorReview
from app.models.tailoring_request import TailoringRequest, TailoringRequestEvent
from app.models.engagement import AIDesign, AIGarmentVideoJob, Subscription
from app.models.platform import AdminAuditLog, AIGenerationBatch, Referral, ReferralAward
from app.models.commission import CommissionRecord, CommissionLedgerEntry, CommissionSettlement
from app.models.financial_ledger import FinancialRefund
from app.models.financial_ledger import FinancialPosting, FinancialTransaction
from app.models.provider_finance import ProviderReceivable
from app.schemas.platform import PlatformConfig
from app.services.platform_service import audit_admin_action, get_platform_config, save_platform_config
from app.services.commission_service import apply_refund_adjustment, create_settlement, reject_settlement
from app.services.provider_payout_service import initiate_settlement_transfer, verify_settlement_transfer
from app.services.financial_reconciliation_service import financial_reconciliation_report
from app.schemas.refunds import RefundRejectionIn
from app.schemas.provider_finance import ReceivableReview
from app.services.refund_service import approve_refund, reconcile_paystack_refund, reject_refund
from app.models.refresh_token import RefreshToken

router = APIRouter()


def _admin(user: User, permission: str = "dashboard:read") -> None:
    require_admin(user, permission)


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


class AdminRoleUpdate(BaseModel):
    role: str = Field(pattern="^(super_admin|operations_admin|finance_admin|marketplace_admin|customer_support_admin|read_only_auditor)$")


class ProductModeration(BaseModel):
    is_active: bool
    reason: str = Field(min_length=3, max_length=500)


class TailorReviewVisibilityUpdate(BaseModel):
    is_visible: bool
    reason: str = Field(min_length=3, max_length=500)


def _day_key(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _daily_series(db: Session, model, start_at: datetime, end_at: datetime, *, count_column=None, sum_column=None):
    day = func.date(model.created_at)
    metric = func.sum(sum_column) if sum_column is not None else func.count(count_column if count_column is not None else model.id)
    rows = db.query(day, metric).filter(model.created_at >= start_at, model.created_at < end_at).group_by(day).all()
    return {_day_key(row[0]): int(row[1] or 0) for row in rows}


def _posting_series(db: Session, start_at: datetime, end_at: datetime, account: str, *, credit_only: bool = False, source_types: set[str] | None = None):
    day = func.date(FinancialPosting.created_at)
    amount = FinancialPosting.credit_kobo if credit_only else FinancialPosting.credit_kobo - FinancialPosting.debit_kobo
    rows = db.query(day, func.sum(amount)).join(
        FinancialTransaction, FinancialTransaction.id == FinancialPosting.transaction_id
    ).filter(FinancialPosting.account_code == account,
             FinancialPosting.created_at >= start_at, FinancialPosting.created_at < end_at)
    if credit_only:
        rows = rows.filter(FinancialPosting.credit_kobo > 0)
    if account == "customer_wallet_liability":
        rows = rows.filter(FinancialTransaction.source_type == "wallet_funding")
    if source_types:
        rows = rows.filter(FinancialTransaction.source_type.in_(source_types))
    rows = rows.group_by(day).all()
    return {_day_key(row[0]): int(row[1] or 0) for row in rows}


def _weekly_monthly_series(day_keys: list[str], daily: dict[str, dict[str, int]]) -> tuple[list[dict], list[dict]]:
    weeks: dict[str, dict[str, int]] = {}
    months: dict[str, dict[str, int]] = {}
    for key in day_keys:
        current = date.fromisoformat(key)
        week_key = f"{current.isocalendar().year}-W{current.isocalendar().week:02d}"
        month_key = current.strftime("%Y-%m")
        for mapping, period in ((weeks, week_key), (months, month_key)):
            totals = mapping.setdefault(period, {name: 0 for name in daily})
            for name, values in daily.items():
                totals[name] += values.get(key, 0)
    weekly = [{"period": period, **values} for period, values in sorted(weeks.items())]
    monthly = [{"period": period, **values} for period, values in sorted(months.items())]
    return weekly, monthly


@router.get("/dashboard")
def admin_dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "dashboard:read")
    now = datetime.now(timezone.utc)
    day_start = datetime.combine(now.date(), time.min, tzinfo=timezone.utc)
    month_start = day_start.replace(day=1)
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
        "active_customers": db.query(User.id).filter(User.role_customer.is_(True), User.is_admin.is_(False), User.is_active.is_(True)).count(),
        "verified_customers": db.query(User.id).filter(User.role_customer.is_(True), User.is_admin.is_(False), User.is_phone_verified.is_(True)).count(),
        "unverified_customers": db.query(User.id).filter(User.role_customer.is_(True), User.is_admin.is_(False), User.is_phone_verified.is_(False)).count(),
        "registrations_today": db.query(User.id).filter(User.created_at >= day_start).count(),
        "registrations_this_month": db.query(User.id).filter(User.created_at >= month_start).count(),
        "total_users": db.query(User.id).count(),
        "active_users": db.query(User.id).filter(User.is_active.is_(True)).count(),
        "suspended_users": db.query(User.id).filter(User.is_active.is_(False)).count(),
        "total_tailors": db.query(Tailor.id).count(),
        "approved_tailors": db.query(Tailor.id).filter(Tailor.is_active.is_(True)).count(),
        "pending_tailors": db.query(Tailor.id).filter(Tailor.approval_status == "pending").count(),
        "approved_sellers": db.query(func.count(func.distinct(SellerApplication.user_id))).filter(SellerApplication.status == "approved").scalar() or 0,
        "pending_seller_applications": db.query(SellerApplication.id).filter(SellerApplication.status == "pending").count(),
        "total_products": db.query(Product.id).count(),
        "active_products": db.query(Product.id).filter(Product.is_active.is_(True)).count(),
        "total_categories": db.query(Category.id).count(),
        "total_orders": db.query(Order.id).count(),
        "pending_orders": db.query(Order.id).filter(Order.status == "pending").count(),
        "processing_orders": db.query(Order.id).filter(Order.status.in_(("accepted", "processing", "shipped"))).count(),
        "completed_orders": db.query(Order.id).filter(Order.status.in_(("delivered", "completed"))).count(),
        "cancelled_orders": db.query(Order.id).filter(Order.status.in_(("cancelled", "canceled"))).count(),
        "refunded_orders": db.query(Order.id).filter(Order.status == "refunded").count(),
        "total_tailoring_requests": db.query(TailoringRequest.id).count(),
        "pending_tailoring_requests": db.query(TailoringRequest.id).filter(TailoringRequest.status.in_(("pending", "requested", "quoted"))).count(),
        "in_progress_tailoring_requests": db.query(TailoringRequest.id).filter(TailoringRequest.status.in_(("accepted", "in_progress", "processing"))).count(),
        "completed_tailoring_requests": db.query(TailoringRequest.id).filter(TailoringRequest.status.in_(("completed", "delivered"))).count(),
        "total_subscriptions": db.query(Subscription.id).count(),
        "active_subscriptions": db.query(Subscription.id).filter(Subscription.status == "active").count(),
        "ai_generations": db.query(AIDesign.id).count(),
        "video_generation_jobs": db.query(AIGarmentVideoJob.id).count(),
        "ai_generation_charges_kobo": db.query(func.coalesce(func.sum(AIGenerationBatch.charged_kobo), 0)).filter(AIGenerationBatch.status == "completed").scalar() or 0,
        "pending_referrals": db.query(Referral.id).filter(Referral.status == "pending").count(),
        "available_referral_awards": db.query(ReferralAward.id).filter(ReferralAward.status == "available").count(),
        "wallet_transactions": db.query(WalletTransaction.id).count(),
        "customer_wallet_liabilities_kobo": (db.query(func.coalesce(func.sum(Wallet.balance_kobo), 0)).scalar() or 0) if has_admin_permission(user, "finance:read") else None,
        "ai_generation_successful_batches": db.query(AIGenerationBatch.id).filter(AIGenerationBatch.status == "completed").count(),
        "ai_generation_failed_batches": db.query(AIGenerationBatch.id).filter(AIGenerationBatch.status == "failed").count(),
        "ai_generated_images": db.query(func.coalesce(func.sum(AIGenerationBatch.generated_count), 0)).filter(AIGenerationBatch.status == "completed").scalar() or 0,
        "pending_support_conversations": db.query(Conversation.id).filter(Conversation.conversation_type == "support", Conversation.status == "open").count(),
        "unread_support_messages": db.query(Notification.id).filter(Notification.user_id == user.id, Notification.event_type == "new_message", Notification.is_read.is_(False)).count(),
        "recent_activity": activities[:20],
    }


@router.get("/users")
def list_users(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), q: str | None = Query(None, max_length=120), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "users:read")
    # Administrator accounts are listed and managed only through the
    # super-admin endpoint, never mixed into the customer directory.
    query = db.query(User).filter(User.is_admin.is_(False))
    if q:
        term = f"%{q.strip()}%"
        query = query.filter((User.phone_number.ilike(term)) | (User.email.ilike(term)))
    rows = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "phone_number": row.phone_number, "email": row.email, "is_active": row.is_active,
             "is_phone_verified": row.is_phone_verified, "role_customer": row.role_customer,
             "role_tailor": row.role_tailor, "is_admin": row.is_admin, "created_at": row.created_at} for row in rows]


@router.patch("/users/{user_id}")
def update_user_state(user_id: int, payload: UserStateUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "users:manage")
    if user_id == user.id and not payload.is_active:
        raise HTTPException(status_code=409, detail="Administrators cannot deactivate their own account.")
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.is_admin and admin_role(user) != "super_admin":
        raise HTTPException(status_code=403, detail="Administrator accounts can only be managed by a super administrator.")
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
    _admin(user, "finance:read")
    rows = db.query(WalletTransaction).order_by(WalletTransaction.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "user_id": row.user_id, "wallet_id": row.wallet_id, "reference": row.reference,
             "transaction_type": row.transaction_type, "status": row.status, "amount_kobo": row.amount_kobo,
             "description": row.description, "created_at": row.created_at} for row in rows]


@router.get("/subscriptions")
def list_all_subscriptions(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "subscriptions:read")
    rows = db.query(Subscription).order_by(Subscription.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "user_id": row.user_id, "plan_id": row.plan_id, "reference": row.reference,
             "status": row.status, "amount_kobo": row.amount_kobo, "currency": row.currency,
             "starts_at": row.starts_at, "ends_at": row.ends_at, "created_at": row.created_at} for row in rows]


@router.get("/ai-generations")
def list_ai_generations(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "ai:read")
    rows = db.query(AIGenerationBatch).order_by(AIGenerationBatch.created_at.desc()).offset(offset).limit(limit).all()
    return {"total_images": db.query(AIDesign.id).count(),
            "total_charged_kobo": db.query(func.coalesce(func.sum(AIGenerationBatch.charged_kobo), 0)).filter(AIGenerationBatch.status == "completed").scalar() or 0,
            "batches": [{"id": row.id, "user_id": row.user_id, "status": row.status,
                         "generated_count": row.generated_count, "charged_kobo": row.charged_kobo,
                         "created_at": row.created_at} for row in rows]}


@router.get("/video-generation-jobs")
def list_video_jobs(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "ai:read")
    rows = db.query(AIGarmentVideoJob).order_by(AIGarmentVideoJob.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "job_reference": row.job_reference, "user_id": row.user_id,
        "design_id": row.design_id, "status": row.status, "progress": row.progress,
        "provider": row.provider, "failure_code": row.failure_code, "created_at": row.created_at} for row in rows]


@router.get("/tailor-reviews")
def list_tailor_reviews(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "tailors:read")
    rows = db.query(TailorReview).order_by(TailorReview.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": r.id, "tailor_id": r.tailor_id, "customer_id": r.customer_id,
        "tailoring_request_id": r.tailoring_request_id, "rating": r.rating, "body": r.body,
        "is_visible": r.is_visible, "created_at": r.created_at} for r in rows]


@router.patch("/tailor-reviews/{review_id}/visibility")
def moderate_tailor_review(review_id: int, payload: TailorReviewVisibilityUpdate,
                           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "tailors:manage")
    review = db.query(TailorReview).filter(TailorReview.id == review_id).with_for_update().first()
    if review is None:
        raise HTTPException(status_code=404, detail="Tailor review not found.")
    review.is_visible = payload.is_visible
    audit_admin_action(db, user.id, "tailor.review.published" if payload.is_visible else "tailor.review.hidden",
                       "tailor_review", review.id, {"reason": payload.reason})
    db.commit()
    return {"id": review.id, "is_visible": review.is_visible}


@router.get("/referrals")
def list_referrals(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "referrals:read")
    rows = db.query(Referral).order_by(Referral.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "referrer_user_id": row.referrer_user_id, "referred_user_id": row.referred_user_id,
             "status": row.status, "eligibility_event": row.eligibility_event,
             "created_at": row.created_at, "qualified_at": row.qualified_at} for row in rows]


@router.get("/platform-config")
def read_platform_config(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "settings:read")
    return get_platform_config(db)


@router.put("/platform-config")
def update_platform_config(payload: PlatformConfig, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "settings:manage")
    config = save_platform_config(db, payload, user.id)
    audit_admin_action(db, user.id, "platform.config.updated", "platform_config", details={"keys": ["ai_billing", "referral_program", "commission_program"]})
    db.commit()
    return config


@router.get("/commissions")
def commission_report(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:read")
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
    _admin(user, "finance:read")
    return financial_reconciliation_report(db)


@router.get("/commission-settlements")
def commission_settlements(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:read")
    rows = db.query(CommissionSettlement).order_by(CommissionSettlement.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": r.id, "provider_type": r.provider_type, "provider_user_id": r.provider_user_id,
        "amount_kobo": r.amount_kobo, "status": r.status, "reference": r.reference, "notes": r.notes,
        "created_at": r.created_at, "settled_at": r.settled_at} for r in rows]


@router.post("/commission-settlements", status_code=201)
def create_commission_settlement(payload: CommissionSettlementCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:manage")
    row = create_settlement(db, provider_type=payload.provider_type, provider_user_id=payload.provider_user_id,
        amount_kobo=payload.amount_kobo, idempotency_key=payload.idempotency_key, created_by=user.id, notes=payload.notes)
    audit_admin_action(db, user.id, "commission.settlement.created", "commission_settlement", row.id,
        {"provider_type": row.provider_type, "provider_user_id": row.provider_user_id, "amount_kobo": row.amount_kobo})
    db.commit()
    return {"id": row.id, "provider_type": row.provider_type, "provider_user_id": row.provider_user_id,
        "amount_kobo": row.amount_kobo, "status": row.status, "idempotency_key": row.idempotency_key}


@router.post("/commission-settlements/{settlement_id}/approve")
def approve_commission_settlement(settlement_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:manage")
    row = initiate_settlement_transfer(db, settlement_id)
    audit_admin_action(db, user.id, "provider.settlement.approved", "commission_settlement", row.id,
        {"amount_kobo": row.amount_kobo, "transfer_reference": row.reference, "status": row.status})
    db.commit()
    return {"id": row.id, "status": row.status, "amount_kobo": row.amount_kobo,
        "transfer_reference": row.reference, "transfer_status": row.transfer_status}


@router.post("/commission-settlements/{settlement_id}/verify-transfer")
def verify_commission_settlement_transfer(settlement_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:manage")
    row = verify_settlement_transfer(db, settlement_id)
    audit_admin_action(db, user.id, "provider.settlement.verified", "commission_settlement", row.id,
        {"amount_kobo": row.amount_kobo, "status": row.status, "transfer_status": row.transfer_status})
    db.commit()
    return {"id": row.id, "status": row.status, "transfer_status": row.transfer_status,
        "amount_kobo": row.amount_kobo, "settled_at": row.settled_at}


@router.post("/commission-settlements/{settlement_id}/reject")
def reject_commission_settlement(settlement_id: int, payload: SettlementRejection, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:manage")
    row = reject_settlement(db, settlement_id, admin_id=user.id, reason=payload.reason)
    audit_admin_action(db, user.id, "provider.settlement.rejected", "commission_settlement", row.id,
        {"amount_kobo": row.amount_kobo, "reason": payload.reason})
    db.commit()
    return {"id": row.id, "status": row.status, "amount_kobo": row.amount_kobo, "funds_released_to_available_balance": True}


@router.get("/refunds")
def list_refund_requests(status_filter: str | None = Query(default=None, alias="status", pattern="^(requested|approved|provider_pending|succeeded|failed|rejected)$"),
                         offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:read")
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
    _admin(user, "finance:manage")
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
    _admin(user, "finance:manage")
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
    _admin(user, "finance:manage")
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
    _admin(user, "finance:manage")
    # This legacy endpoint used to alter commission figures without issuing a
    # customer refund. Refuse that accounting-only mutation until a verified
    # payment refund workflow has completed.
    raise HTTPException(status_code=409, detail="Refund accounting changes are allowed only after a verified wallet or Paystack refund. No refund was issued.")


@router.get("/audit-logs")
def list_audit_logs(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "audit:read")
    return db.query(AdminAuditLog).order_by(AdminAuditLog.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/provider-receivables")
def provider_receivables(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:read")
    rows = db.query(ProviderReceivable).order_by(ProviderReceivable.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "provider_user_id": row.provider_user_id, "source_type": row.source_type,
        "source_id": row.source_id, "original_amount_kobo": row.original_amount_kobo,
        "outstanding_amount_kobo": row.outstanding_amount_kobo, "status": row.status,
        "review_note": row.review_note, "created_at": row.created_at} for row in rows]


@router.post("/provider-receivables/{receivable_id}/review")
def review_provider_receivable(receivable_id: int, payload: ReceivableReview,
                               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user, "finance:manage")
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


@router.get("/admins")
def list_admin_accounts(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if admin_role(user) != "super_admin":
        raise HTTPException(403, "Super administrator permission required.")
    rows = db.query(User).filter(User.is_admin.is_(True)).order_by(User.created_at.asc()).all()
    return [{"id": row.id, "phone_number": row.phone_number, "email": row.email,
             "role": admin_role(row), "is_active": row.is_active, "created_at": row.created_at}
            for row in rows]


@router.patch("/admins/{admin_id}/role")
def change_admin_role(admin_id: int, payload: AdminRoleUpdate,
                      db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if admin_role(user) != "super_admin":
        raise HTTPException(403, "Super administrator permission required.")
    if admin_id == user.id:
        raise HTTPException(409, "Administrators cannot change their own role.")
    target = db.query(User).filter(User.id == admin_id, User.is_admin.is_(True)).with_for_update().first()
    if target is None:
        raise HTTPException(404, "Administrator account not found.")
    if admin_role(target) == "super_admin" and payload.role != "super_admin":
        active_super_admins = db.query(User.id).filter(
            User.is_admin.is_(True), User.admin_role == "super_admin", User.is_active.is_(True)
        ).count()
        if target.is_active and active_super_admins <= 1:
            raise HTTPException(409, "The last active super administrator cannot be demoted.")
    old_role = admin_role(target)
    target.admin_role = payload.role
    now = datetime.now(timezone.utc)
    db.query(RefreshToken).filter(
        RefreshToken.user_id == target.id, RefreshToken.revoked_at.is_(None)
    ).update({RefreshToken.revoked_at: now}, synchronize_session=False)
    audit_admin_action(db, user.id, "admin.role.changed", "user", target.id,
                       {"old_role": old_role, "new_role": payload.role})
    db.commit()
    return {"id": target.id, "role": payload.role, "sessions_revoked": True}


@router.get("/catalog/products")
def admin_catalog_products(
    q: str | None = Query(None, max_length=120),
    active: bool | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_admin(user, "marketplace:read")
    query = db.query(Product).options(joinedload(Product.images), joinedload(Product.category))
    if q:
        term = f"%{q.strip()}%"
        query = query.filter(Product.name.ilike(term) | Product.slug.ilike(term))
    if active is not None:
        query = query.filter(Product.is_active.is_(active))
    rows = query.order_by(Product.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": row.id, "seller_id": row.seller_id, "category_id": row.category_id,
             "category": row.category.name if row.category else None, "name": row.name,
             "slug": row.slug, "price": float(row.price), "currency": row.currency,
             "stock_quantity": row.stock_quantity, "condition": row.condition,
             "is_active": row.is_active, "created_at": row.created_at,
             "images": [{"id": image.id, "image_url": image.image_url, "alt_text": image.alt_text}
                        for image in row.images]} for row in rows]


@router.get("/catalog/categories")
def admin_catalog_categories(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "marketplace:read")
    rows = db.query(Category).order_by(Category.name).all()
    return [{"id": row.id, "name": row.name, "slug": row.slug,
             "description": row.description, "is_active": row.is_active}
            for row in rows]


@router.patch("/catalog/products/{product_id}")
def moderate_catalog_product(
    product_id: int,
    payload: ProductModeration,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_admin(user, "marketplace:manage")
    product = db.query(Product).filter(Product.id == product_id).with_for_update().first()
    if product is None:
        raise HTTPException(404, "Product not found.")
    product.is_active = payload.is_active
    audit_admin_action(db, user.id, "marketplace.product.activated" if payload.is_active else "marketplace.product.suspended",
                       "product", product.id, {"reason": payload.reason[:500]})
    db.commit()
    return {"id": product.id, "is_active": product.is_active}


@router.get("/users/{user_id}/profile")
def admin_user_profile(user_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "users:read")
    target = db.query(User).filter(User.id == user_id).first()
    if target is None:
        raise HTTPException(404, "User not found.")
    wallet = db.query(Wallet).filter(Wallet.user_id == target.id).first()
    latest_orders = db.query(Order).filter(
        (Order.customer_id == target.id) | (Order.seller_id == target.id)
    ).order_by(Order.created_at.desc()).limit(10).all()
    auditor = admin_role(user) == "read_only_auditor"
    return {
        "id": target.id, "phone_number": "[REDACTED]" if auditor else target.phone_number,
        "email": "[REDACTED]" if auditor and target.email else target.email,
        "is_active": target.is_active, "is_phone_verified": target.is_phone_verified,
        "role_customer": target.role_customer, "role_tailor": target.role_tailor,
        "is_admin": target.is_admin, "created_at": target.created_at,
        "wallet": {"currency": wallet.currency, "balance_kobo": wallet.balance_kobo} if wallet else None,
        "counts": {
            "wallet_transactions": db.query(WalletTransaction.id).filter(WalletTransaction.user_id == target.id).count(),
            "marketplace_orders": db.query(Order.id).filter((Order.customer_id == target.id) | (Order.seller_id == target.id)).count(),
            "tailoring_requests": db.query(TailoringRequest.id).filter(
                (TailoringRequest.customer_id == target.id)
            ).count(),
            "ai_designs": db.query(AIDesign.id).filter(AIDesign.user_id == target.id).count(),
            "subscriptions": db.query(Subscription.id).filter(Subscription.user_id == target.id).count(),
        },
        "recent_orders": [{"id": row.id, "order_number": row.order_number, "status": row.status,
                           "payment_status": row.payment_status, "total": float(row.total), "created_at": row.created_at}
                          for row in latest_orders],
    }


@router.get("/analytics")
def admin_analytics(
    start_date: date | None = None,
    end_date: date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_admin(user, "analytics:read")
    end_day = end_date or datetime.now(timezone.utc).date()
    start_day = start_date or (end_day - timedelta(days=29))
    if start_day > end_day or (end_day - start_day).days > 365:
        raise HTTPException(422, "Date range must be ordered and no longer than 366 days.")
    start_at = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
    end_at = datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=timezone.utc)
    day_keys = [(start_day + timedelta(days=index)).isoformat()
                for index in range((end_day - start_day).days + 1)]

    users = _daily_series(db, User, start_at, end_at)
    orders = _daily_series(db, Order, start_at, end_at)
    tailoring = _daily_series(db, TailoringRequest, start_at, end_at)
    ai_requests = _daily_series(db, AIGenerationBatch, start_at, end_at)
    ai_images = _daily_series(db, AIGenerationBatch, start_at, end_at, sum_column=AIGenerationBatch.generated_count)
    ai_charges = _daily_series(db, AIGenerationBatch, start_at, end_at, sum_column=AIGenerationBatch.charged_kobo)
    commission_accrual = _daily_series(
        db, CommissionRecord, start_at, end_at,
        sum_column=CommissionRecord.commission_kobo - CommissionRecord.refunded_commission_kobo,
    )
    batch_statuses = dict(db.query(AIGenerationBatch.status, func.count(AIGenerationBatch.id))
                          .filter(AIGenerationBatch.created_at >= start_at, AIGenerationBatch.created_at < end_at)
                          .group_by(AIGenerationBatch.status).all())
    order_statuses = dict(db.query(Order.status, func.count(Order.id)).group_by(Order.status).all())
    tailoring_statuses = dict(db.query(TailoringRequest.status, func.count(TailoringRequest.id)).group_by(TailoringRequest.status).all())
    financial_daily = {
        "marketplace_gross_kobo": _posting_series(db, start_at, end_at, "pending_order_funds", credit_only=True, source_types={"marketplace_checkout"}),
        "tailoring_gross_kobo": _posting_series(db, start_at, end_at, "pending_order_funds", credit_only=True, source_types={"tailoring_quotation"}),
        "platform_commission_kobo": _posting_series(db, start_at, end_at, "platform_earned_commission"),
        "wallet_deposits_kobo": _posting_series(db, start_at, end_at, "customer_wallet_liability", credit_only=True),
        "processing_fees_kobo": {key: -value for key, value in _posting_series(db, start_at, end_at, "payment_processing_fee_expense").items()},
    }
    weekly_financial, monthly_financial = _weekly_monthly_series(day_keys, financial_daily)
    completed_order_dates = db.query(
        OrderStatusEvent.order_id.label("order_id"), func.max(OrderStatusEvent.created_at).label("completed_at")
    ).filter(OrderStatusEvent.status == "completed").group_by(OrderStatusEvent.order_id).subquery()
    completed_tailoring_dates = db.query(
        TailoringRequestEvent.request_id.label("request_id"), func.max(TailoringRequestEvent.created_at).label("completed_at")
    ).filter(TailoringRequestEvent.status == "completed").group_by(TailoringRequestEvent.request_id).subquery()
    seller_rows = db.query(
        Order.seller_id, func.max(SellerApplication.business_name), func.count(Order.id),
        func.sum(Order.total),
    ).join(SellerApplication, SellerApplication.user_id == Order.seller_id).join(
        completed_order_dates, completed_order_dates.c.order_id == Order.id
    ).filter(
        SellerApplication.status == "approved", Order.status == "completed", Order.payment_status == "success",
        completed_order_dates.c.completed_at >= start_at, completed_order_dates.c.completed_at < end_at,
    ).group_by(Order.seller_id).order_by(func.sum(Order.total).desc(), func.count(Order.id).desc()).limit(10).all()
    tailor_rows = db.query(
        Tailor.id, Tailor.business_name, func.count(TailoringRequest.id),
        func.sum(TailoringRequest.payment_amount_kobo),
    ).join(TailoringRequest, TailoringRequest.tailor_id == Tailor.id).join(
        completed_tailoring_dates, completed_tailoring_dates.c.request_id == TailoringRequest.id
    ).filter(
        Tailor.approval_status == "approved", TailoringRequest.status == "completed",
        TailoringRequest.payment_status == "success", completed_tailoring_dates.c.completed_at >= start_at,
        completed_tailoring_dates.c.completed_at < end_at,
    ).group_by(Tailor.id, Tailor.business_name).order_by(
        func.sum(TailoringRequest.payment_amount_kobo).desc(), func.count(TailoringRequest.id).desc()
    ).limit(10).all()
    eligible_orders = db.query(Order.id).join(
        completed_order_dates, completed_order_dates.c.order_id == Order.id
    ).filter(
        Order.status == "completed", Order.payment_status == "success",
        completed_order_dates.c.completed_at >= start_at, completed_order_dates.c.completed_at < end_at,
    ).subquery()
    popular_products = db.query(
        Product.id, Product.name, func.sum(OrderItem.quantity),
        func.sum(OrderItem.unit_price * OrderItem.quantity),
    ).join(OrderItem, OrderItem.product_id == Product.id).join(Order, Order.id == OrderItem.order_id).filter(
        Order.id.in_(eligible_orders.select()),
    ).group_by(Product.id, Product.name).order_by(func.sum(OrderItem.quantity).desc()).limit(10).all()
    popular_categories = db.query(
        Category.id, Category.name, func.sum(OrderItem.quantity),
        func.sum(OrderItem.unit_price * OrderItem.quantity),
    ).join(Product, Product.category_id == Category.id).join(OrderItem, OrderItem.product_id == Product.id).join(
        Order, Order.id == OrderItem.order_id
    ).filter(Order.id.in_(eligible_orders.select())).group_by(Category.id, Category.name).order_by(
        func.sum(OrderItem.quantity).desc()
    ).limit(10).all()
    commission_rows = db.query(
        FinancialTransaction.source_type,
        func.sum(FinancialPosting.credit_kobo - FinancialPosting.debit_kobo),
    ).join(FinancialPosting, FinancialPosting.transaction_id == FinancialTransaction.id).filter(
        FinancialPosting.account_code == "platform_earned_commission",
        FinancialPosting.created_at >= start_at, FinancialPosting.created_at < end_at,
    ).group_by(FinancialTransaction.source_type).all()
    commission_by_type = {kind: int(amount or 0) for kind, amount in commission_rows} if has_admin_permission(user, "finance:read") else None
    daily_reports = [{"date": key, **{name: values.get(key, 0) for name, values in financial_daily.items()}} for key in day_keys]
    return {
        "start_date": start_day.isoformat(), "end_date": end_day.isoformat(),
        "series": {
            "registrations": [{"date": key, "count": users.get(key, 0)} for key in day_keys],
            "marketplace_orders": [{"date": key, "count": orders.get(key, 0)} for key in day_keys],
            "tailoring_requests": [{"date": key, "count": tailoring.get(key, 0)} for key in day_keys],
            "ai_requests": [{"date": key, "count": ai_requests.get(key, 0)} for key in day_keys],
            "ai_images": [{"date": key, "count": ai_images.get(key, 0)} for key in day_keys],
            "ai_charged_kobo": ([{"date": key, "amount_kobo": ai_charges.get(key, 0)} for key in day_keys]
                                if has_admin_permission(user, "finance:read") else None),
            "commission_accrued_kobo": ([{"date": key, "amount_kobo": commission_accrual.get(key, 0)} for key in day_keys]
                                         if has_admin_permission(user, "finance:read") else None),
        },
        "financial": {"daily": daily_reports, "weekly": weekly_financial, "monthly": monthly_financial} if has_admin_permission(user, "finance:read") else None,
        "commission_breakdown_kobo": ({
            "seller": commission_by_type.get("marketplace_order", 0),
            "tailor": commission_by_type.get("tailoring_quotation", 0),
            "refund_adjustments": commission_by_type.get("refund", 0),
        } if commission_by_type is not None else None),
        "top_sellers": [{"user_id": uid, "business_name": name, "completed_orders": int(count),
                          "completed_gross_naira": float(gross or 0)} for uid, name, count, gross in seller_rows],
        "top_tailors": [{"tailor_id": tid, "business_name": name, "completed_orders": int(count),
                          "completed_gross_kobo": int(gross or 0)} for tid, name, count, gross in tailor_rows],
        "popular_products": [{"product_id": pid, "name": name, "units_sold": int(quantity or 0),
                              "gross_naira": float(gross or 0)} for pid, name, quantity, gross in popular_products],
        "popular_categories": [{"category_id": cid, "name": name, "units_sold": int(quantity or 0),
                                "gross_naira": float(gross or 0)} for cid, name, quantity, gross in popular_categories],
        "order_statuses": order_statuses,
        "tailoring_statuses": tailoring_statuses,
        "ai_batch_statuses": batch_statuses,
    }


@router.get("/financial-reports")
def admin_financial_reports(start_date: date | None = None, end_date: date | None = None,
                            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "finance:read")
    end_day = end_date or datetime.now(timezone.utc).date()
    start_day = start_date or (end_day - timedelta(days=29))
    if start_day > end_day or (end_day - start_day).days > 365:
        raise HTTPException(422, "Date range must be ordered and no longer than 366 days.")
    start_at = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
    end_at = datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=timezone.utc)
    day_keys = [(start_day + timedelta(days=index)).isoformat() for index in range((end_day-start_day).days+1)]
    daily = {
        "marketplace_gross_kobo": _posting_series(db, start_at, end_at, "pending_order_funds", credit_only=True, source_types={"marketplace_checkout"}),
        "tailoring_gross_kobo": _posting_series(db, start_at, end_at, "pending_order_funds", credit_only=True, source_types={"tailoring_quotation"}),
        "platform_commission_kobo": _posting_series(db, start_at, end_at, "platform_earned_commission"),
        "wallet_deposits_kobo": _posting_series(db, start_at, end_at, "customer_wallet_liability", credit_only=True),
        "processing_fees_kobo": {key: -value for key, value in _posting_series(db, start_at, end_at, "payment_processing_fee_expense").items()},
    }
    weekly, monthly = _weekly_monthly_series(day_keys, daily)
    daily_rows = [{"date": key, **{name: values.get(key, 0) for name, values in daily.items()}} for key in day_keys]
    all_time = db.query(FinancialPosting.account_code,
                        func.sum(FinancialPosting.credit_kobo - FinancialPosting.debit_kobo)).filter(
        FinancialPosting.account_code.in_({"platform_earned_commission", "customer_wallet_liability", "pending_order_funds"})
    ).group_by(FinancialPosting.account_code).all()
    totals = {key: int(value or 0) for key, value in all_time}
    return {"start_date": start_day.isoformat(), "end_date": end_day.isoformat(),
            "series": {"daily": daily_rows, "weekly": weekly, "monthly": monthly},
            "lifetime_ledger_balances_kobo": {"platform_earned_commission": totals.get("platform_earned_commission", 0),
                                               "customer_wallet_liability": totals.get("customer_wallet_liability", 0),
                                               "pending_order_funds": totals.get("pending_order_funds", 0)}}
