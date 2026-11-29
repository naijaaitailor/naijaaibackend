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
from app.models.tailor import Tailor
from app.models.engagement import AIDesign, Subscription
from app.models.platform import AdminAuditLog, AIGenerationBatch, Referral, ReferralAward
from app.schemas.platform import PlatformConfig
from app.services.platform_service import audit_admin_action, get_platform_config, save_platform_config

router = APIRouter()


def _admin(user: User) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access required.")


class UserStateUpdate(BaseModel):
    is_active: bool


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
    audit_admin_action(db, user.id, "platform.config.updated", "platform_config", details={"keys": ["ai_billing", "referral_program"]})
    db.commit()
    return config


@router.get("/audit-logs")
def list_audit_logs(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    return db.query(AdminAuditLog).order_by(AdminAuditLog.created_at.desc()).offset(offset).limit(limit).all()
