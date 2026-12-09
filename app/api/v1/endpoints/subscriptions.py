import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.wallets import paystack_request
from app.core.database import get_db
from app.core.config import settings
from app.core.admin_permissions import require_admin
from app.dependencies.auth import get_current_user
from app.models.engagement import Subscription, SubscriptionPlan
from app.models.user import User
from app.services.platform_service import audit_admin_action, qualify_referral_for_event
from app.schemas.engagement import SubscriptionOut, SubscriptionPlanCreate, SubscriptionPlanOut, SubscriptionPurchase

router = APIRouter()


@router.get("/plans", response_model=list[SubscriptionPlanOut])
def list_plans(db: Session = Depends(get_db)):
    return db.query(SubscriptionPlan).filter(SubscriptionPlan.is_active.is_(True)).order_by(SubscriptionPlan.price_kobo).all()


@router.post("/plans", response_model=SubscriptionPlanOut, status_code=201)
def create_plan(payload: SubscriptionPlanCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "settings:manage")
    row = SubscriptionPlan(**payload.model_dump(), currency="NGN", is_active=True)
    db.add(row)
    try:
        db.flush()
        audit_admin_action(db, user.id, "subscription.plan.created", "subscription_plan", row.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A plan with that name or slug already exists.") from exc
    db.refresh(row)
    return row


@router.get("/plans/admin", response_model=list[SubscriptionPlanOut])
def list_plans_admin(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "settings:read")
    return db.query(SubscriptionPlan).order_by(SubscriptionPlan.price_kobo, SubscriptionPlan.id).all()


@router.put("/plans/{plan_id}", response_model=SubscriptionPlanOut)
def update_plan(plan_id: int, payload: SubscriptionPlanCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "settings:manage")
    row = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == plan_id).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Subscription plan not found.")
    before = {key: getattr(row, key) for key in SubscriptionPlanCreate.model_fields}
    for key, value in payload.model_dump().items():
        setattr(row, key, value)
    try:
        db.flush()
        audit_admin_action(db, user.id, "subscription.plan.updated", "subscription_plan", row.id,
                           {"before": before, "after": payload.model_dump()})
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A plan with that name or slug already exists.") from exc
    db.refresh(row)
    return row


@router.delete("/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_plan(plan_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "settings:manage")
    row = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == plan_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Plan not found.")
    row.is_active = False
    audit_admin_action(db, user.id, "subscription.plan.archived", "subscription_plan", row.id)
    db.commit()


@router.post("/purchase", response_model=SubscriptionOut, status_code=201)
def purchase_subscription(payload: SubscriptionPurchase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == payload.plan_id, SubscriptionPlan.is_active.is_(True)).first()
    if plan is None:
        raise HTTPException(status_code=404, detail="Active subscription plan not found.")
    reference = "NATSUB_" + secrets.token_hex(16)
    if plan.price_kobo > 0 and payload.email is None:
        raise HTTPException(status_code=422, detail="An email address is required for paid subscriptions.")
    row = Subscription(user_id=user.id, plan_id=plan.id, reference=reference,
                       status="active" if plan.price_kobo == 0 else "pending",
                       amount_kobo=plan.price_kobo, currency="NGN")
    db.add(row)
    if plan.price_kobo == 0:
        now = datetime.now(timezone.utc)
        prior = db.query(Subscription).filter(Subscription.user_id == user.id, Subscription.status == "active", Subscription.ends_at > now).order_by(Subscription.ends_at.desc()).first()
        row.starts_at = prior.ends_at if prior else now
        row.ends_at = row.starts_at + timedelta(days=plan.duration_days)
        qualify_referral_for_event(db, user.id, "first_subscription")
        db.commit()
        db.refresh(row)
        return row
    db.commit()
    try:
        result = paystack_request("POST", "/transaction/initialize", payload={
            "email": str(payload.email),
            "amount": plan.price_kobo,
            "currency": "NGN",
            "reference": reference,
            "callback_url": f"{settings.FRONTEND_BASE_URL.rstrip('/')}/pricing",
            "metadata": {"user_id": user.id, "plan_id": plan.id, "purpose": "naija_ai_tailor_subscription"},
        })
    except HTTPException:
        row.status = "failed"
        db.commit()
        raise
    checkout_url = result.get("authorization_url")
    if not checkout_url:
        row.status = "failed"
        db.commit()
        raise HTTPException(status_code=502, detail="Paystack did not return a checkout URL.")
    row.checkout_url = checkout_url
    db.commit()
    db.refresh(row)
    return row


@router.get("/me", response_model=list[SubscriptionOut])
def my_subscriptions(offset: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(Subscription).filter(Subscription.user_id == user.id).order_by(Subscription.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/verify/{reference}", response_model=SubscriptionOut)
def verify_subscription(reference: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(Subscription).filter(Subscription.reference == reference, Subscription.user_id == user.id).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Subscription purchase not found.")
    if row.status == "active":
        return row
    if row.status != "pending":
        raise HTTPException(status_code=409, detail="This subscription purchase is no longer pending.")
    data = paystack_request("GET", f"/transaction/verify/{reference}")
    if data.get("reference") != reference or str(data.get("currency", "")).upper() != "NGN" or int(data.get("amount", -1)) != row.amount_kobo:
        raise HTTPException(status_code=400, detail="Verified payment details do not match this subscription purchase.")
    if data.get("status") != "success":
        row.status = "failed"
        db.commit()
        raise HTTPException(status_code=402, detail="Subscription payment has not succeeded.")
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.id == row.plan_id).first()
    if plan is None:
        raise HTTPException(status_code=409, detail="The purchased plan is no longer available.")
    now = datetime.now(timezone.utc)
    prior = db.query(Subscription).filter(Subscription.user_id == user.id, Subscription.status == "active", Subscription.ends_at > now).order_by(Subscription.ends_at.desc()).first()
    row.starts_at = prior.ends_at if prior else now
    row.ends_at = row.starts_at + timedelta(days=plan.duration_days)
    row.status = "active"
    qualify_referral_for_event(db, user.id, "first_subscription")
    db.commit()
    db.refresh(row)
    return row
