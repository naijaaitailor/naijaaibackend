import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.engagement import Subscription, SubscriptionPlan
from app.models.platform import AdminAuditLog, PlatformSetting, Referral, ReferralAward, ReferralCode
from app.schemas.platform import PlatformConfig


DEFAULT_CONFIG = {
    # Existing behavior counts successful output images for the account's
    # lifetime; keep that quota period while increasing the default allowance.
    "ai_billing": {"free_quota": 20, "price_kobo": 10_000},
    "commission_program": {
        "seller_rate_bps": 200,
        "tailor_rate_bps": 300,
        "fee_policy": "deduct_from_provider",
        "collection_enabled": False,
    },
    "discovery": {"nearby_radius_km": 50},
    "referral_program": {
        "enabled": True,
        "eligibility_event": "verified_registration",
        "expiration_days": 30,
        "milestones": [
            {"count": 1, "options": [{"plan_slug": "free", "days": 1}]},
            {"count": 2, "options": [{"plan_slug": "pro", "days": 1}]},
            {"count": 3, "options": [{"plan_slug": "premium", "days": 1}]},
            {"count": 15, "options": [
                {"plan_slug": "free", "days": 15},
                {"plan_slug": "pro", "days": 10},
                {"plan_slug": "premium", "days": 5},
            ]},
        ],
    },
}


def get_platform_config(db: Session) -> dict:
    row = db.query(PlatformSetting).filter(PlatformSetting.key == "platform_config").first()
    value = {**DEFAULT_CONFIG, **(row.value if row else {})}
    value["ai_billing"] = {**DEFAULT_CONFIG["ai_billing"], **value.get("ai_billing", {})}
    value["commission_program"] = {**DEFAULT_CONFIG["commission_program"], **value.get("commission_program", {})}
    value["discovery"] = {**DEFAULT_CONFIG["discovery"], **value.get("discovery", {})}
    value["referral_program"] = {**DEFAULT_CONFIG["referral_program"], **value.get("referral_program", {})}
    return value


def save_platform_config(db: Session, config: PlatformConfig, admin_id: int) -> dict:
    value = config.model_dump(mode="json")
    row = db.query(PlatformSetting).filter(PlatformSetting.key == "platform_config").with_for_update().first()
    if row is None:
        row = PlatformSetting(key="platform_config", value=value, updated_by=admin_id)
        db.add(row)
    else:
        row.value = value
        row.updated_by = admin_id
    db.flush()
    return value


def ensure_referral_code(db: Session, user_id: int) -> ReferralCode:
    row = db.query(ReferralCode).filter(ReferralCode.user_id == user_id).first()
    if row:
        return row
    for _ in range(8):
        candidate = ReferralCode(user_id=user_id, code=secrets.token_urlsafe(8).replace("-", "").replace("_", "").upper()[:12])
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
            return candidate
        except IntegrityError:
            row = db.query(ReferralCode).filter(ReferralCode.user_id == user_id).first()
            if row:
                return row
    raise HTTPException(503, "Could not allocate a referral code. Please retry.")


def attach_referral(db: Session, referred_user_id: int, code: str | None, config: dict) -> None:
    code_row = ensure_referral_code(db, referred_user_id)
    if not code:
        return
    referrer_code = db.query(ReferralCode).filter(ReferralCode.code == code.strip().upper()).first()
    if referrer_code is None:
        raise HTTPException(422, "Referral code is invalid.")
    if referrer_code.user_id == referred_user_id:
        raise HTTPException(422, "You cannot refer your own account.")
    event = config["referral_program"]["eligibility_event"]
    now = datetime.now(timezone.utc)
    referral = Referral(
        referrer_user_id=referrer_code.user_id,
        referred_user_id=referred_user_id,
        code_id=referrer_code.id,
        eligibility_event=event,
        status="eligible" if event == "verified_registration" else "pending",
        qualified_at=now if event == "verified_registration" else None,
    )
    db.add(referral)
    db.flush()
    if event == "verified_registration":
        _create_milestone_awards(db, referrer_code.user_id, config)


def _create_milestone_awards(db: Session, user_id: int, config: dict) -> None:
    program = config["referral_program"]
    if not program["enabled"]:
        return
    count = db.query(Referral.id).filter(Referral.referrer_user_id == user_id, Referral.status == "eligible").count()
    now = datetime.now(timezone.utc)
    for milestone in program["milestones"]:
        if count < milestone["count"]:
            break
        exists = db.query(ReferralAward.id).filter(
            ReferralAward.user_id == user_id,
            ReferralAward.milestone_count == milestone["count"],
        ).first()
        if not exists:
            award = ReferralAward(
                user_id=user_id,
                milestone_count=milestone["count"],
                reward_options=milestone["options"],
                status="available",
                expires_at=now + timedelta(days=program["expiration_days"]),
            )
            db.add(award)
            db.flush()
            if len(milestone["options"]) == 1:
                _apply_reward_option(db, award, milestone["options"][0], now)
    db.flush()


def _apply_reward_option(db: Session, award: ReferralAward, choice: dict, now: datetime) -> bool:
    plan = db.query(SubscriptionPlan).filter(
        SubscriptionPlan.slug == choice["plan_slug"],
        SubscriptionPlan.is_active.is_(True),
    ).first()
    if plan is None:
        return False
    prior = db.query(Subscription).filter(
        Subscription.user_id == award.user_id,
        Subscription.status == "active",
        Subscription.ends_at > now,
    ).order_by(Subscription.ends_at.desc()).first()
    starts_at = prior.ends_at if prior else now
    subscription = Subscription(
        user_id=award.user_id,
        plan_id=plan.id,
        reference="NATREF_" + secrets.token_hex(16),
        status="active",
        amount_kobo=0,
        currency="NGN",
        starts_at=starts_at,
        ends_at=starts_at + timedelta(days=int(choice["days"])),
    )
    db.add(subscription)
    db.flush()
    award.selected_plan_id = plan.id
    award.subscription_id = subscription.id
    award.status = "awarded"
    award.awarded_at = now
    return True


def qualify_referral_for_event(db: Session, referred_user_id: int, event: str) -> None:
    config = get_platform_config(db)
    referral = db.query(Referral).filter(
        Referral.referred_user_id == referred_user_id,
        Referral.status == "pending",
        Referral.eligibility_event == event,
    ).with_for_update().first()
    if referral is None or not config["referral_program"]["enabled"]:
        return
    referrer = db.query(ReferralCode.user_id).filter(ReferralCode.user_id == referral.referrer_user_id).with_for_update().first()
    if referrer is None:
        return
    referral.status = "eligible"
    referral.qualified_at = datetime.now(timezone.utc)
    db.flush()
    _create_milestone_awards(db, referral.referrer_user_id, config)


def claim_referral_award(db: Session, user_id: int, award_id: int, plan_slug: str) -> ReferralAward:
    award = db.query(ReferralAward).filter(
        ReferralAward.id == award_id,
        ReferralAward.user_id == user_id,
    ).with_for_update().first()
    if award is None:
        raise HTTPException(404, "Referral reward not found.")
    if award.status != "available":
        raise HTTPException(409, "This referral reward is no longer available.")
    now = datetime.now(timezone.utc)
    expires_at = award.expires_at.replace(tzinfo=timezone.utc) if award.expires_at.tzinfo is None else award.expires_at.astimezone(timezone.utc)
    if expires_at <= now:
        award.status = "expired"
        db.commit()
        raise HTTPException(410, "This referral reward has expired.")
    choice = next((item for item in award.reward_options if item["plan_slug"] == plan_slug), None)
    if choice is None:
        raise HTTPException(422, "Choose one of the reward options for this milestone.")
    if not _apply_reward_option(db, award, choice, now):
        raise HTTPException(409, f"The {plan_slug} subscription plan must be configured before this reward can be claimed.")
    db.commit()
    db.refresh(award)
    return award


def referral_summary(db: Session, user_id: int) -> dict:
    code = ensure_referral_code(db, user_id)
    now = datetime.now(timezone.utc)
    db.query(ReferralAward).filter(
        ReferralAward.user_id == user_id,
        ReferralAward.status == "available",
        ReferralAward.expires_at <= now,
    ).update({ReferralAward.status: "expired"}, synchronize_session=False)
    referrals = db.query(Referral).filter(Referral.referrer_user_id == user_id)
    awards = db.query(ReferralAward).filter(ReferralAward.user_id == user_id).order_by(ReferralAward.milestone_count)
    db.commit()
    return {
        "code": code.code,
        "total_referrals": referrals.count(),
        "eligible_referrals": referrals.filter(Referral.status == "eligible").count(),
        "pending_referrals": referrals.filter(Referral.status == "pending").count(),
        "awards": awards.all(),
    }


def audit_admin_action(db: Session, admin_id: int, action: str, target_type: str, target_id: int | str | None = None, details: dict | None = None) -> None:
    db.add(AdminAuditLog(
        admin_id=admin_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        details=details,
    ))
