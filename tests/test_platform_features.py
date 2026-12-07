import base64
import copy
import io
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException, UploadFile
from openai import APIStatusError
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.datastructures import Headers

from app.api.v1.endpoints import ai_designs
from app.core.database import Base
from app.core.security import hash_password
from app.models.engagement import AIDesign, Subscription, SubscriptionPlan
from app.models.platform import Referral, ReferralAward, ReferralCode
from app.models.user import User
from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction
from app.schemas.platform import AIBillingConfig, PlatformConfig, ReferralProgramConfig
from app.services.platform_service import (
    DEFAULT_CONFIG,
    attach_referral,
    claim_referral_award,
    get_platform_config,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _user(db, suffix: int) -> User:
    row = User(phone_number=f"+234800001{suffix:04d}", password_hash=hash_password("test-password"), is_active=True)
    db.add(row)
    db.flush()
    db.add(Wallet(user_id=row.id, wallet_number=f"82{row.id:010d}", currency="NGN", balance_kobo=500_000))
    db.flush()
    return row


def _upload() -> UploadFile:
    image = io.BytesIO()
    Image.new("RGB", (8, 8), color="navy").save(image, format="PNG")
    return UploadFile(filename="fabric.png", file=io.BytesIO(image.getvalue()), headers=Headers({"content-type": "image/png"}))


def _seed_plans(db):
    plans = [
        SubscriptionPlan(name="Free", slug="free", description="Browse makers without advertisements.", price_kobo=0, currency="NGN", billing_interval="one_time", duration_days=30, features=["Discover tailors", "No advertisements"], is_active=True),
        SubscriptionPlan(name="Pro", slug="pro", description="Pro access.", price_kobo=500_000, currency="NGN", billing_interval="monthly", duration_days=30, features=[], is_active=True),
        SubscriptionPlan(name="Premium", slug="premium", description="Premium access.", price_kobo=1_000_000, currency="NGN", billing_interval="monthly", duration_days=30, features=[], is_active=True),
    ]
    db.add_all(plans)
    db.flush()


def test_referral_milestones_are_unique_and_15_referral_choice_is_granted(db):
    _seed_plans(db)
    owner = _user(db, 1)
    owner_code = ReferralCode(user_id=owner.id, code="MAKER123")
    db.add(owner_code)
    db.flush()
    config = copy.deepcopy(DEFAULT_CONFIG)

    for index in range(2, 17):
        referred = _user(db, index)
        attach_referral(db, referred.id, "maker123", config)
    db.commit()

    awards = db.query(ReferralAward).filter_by(user_id=owner.id).order_by(ReferralAward.milestone_count).all()
    assert [award.milestone_count for award in awards] == [1, 2, 3, 15]
    assert [award.status for award in awards[:3]] == ["awarded", "awarded", "awarded"]
    assert awards[3].status == "available"
    assert db.query(Referral).filter_by(referrer_user_id=owner.id, status="eligible").count() == 15

    summary = claim_referral_award(db, owner.id, awards[3].id, "pro")
    assert summary.status == "awarded"
    assert summary.selected_plan_id is not None
    subscription = db.query(Subscription).filter_by(id=summary.subscription_id).one()
    assert subscription.amount_kobo == 0
    assert (subscription.ends_at - subscription.starts_at).days == 10

    with pytest.raises(HTTPException) as repeated:
        claim_referral_award(db, owner.id, awards[3].id, "free")
    assert repeated.value.status_code == 409


def test_referral_config_defaults_and_validation(db):
    config = PlatformConfig.model_validate(DEFAULT_CONFIG)
    assert config.ai_billing.free_quota == 20
    assert config.ai_billing.price_kobo == 10_000
    assert [row.count for row in config.referral_program.milestones] == [1, 2, 3, 15]
    with pytest.raises(ValueError):
        ReferralProgramConfig.model_validate({
            "enabled": True,
            "eligibility_event": "verified_registration",
            "expiration_days": 30,
            "milestones": [{"count": 2, "options": [{"plan_slug": "free", "days": 1}]}, {"count": 2, "options": [{"plan_slug": "pro", "days": 1}] }],
        })
    assert get_platform_config(db)["ai_billing"]["price_kobo"] == 10_000


def test_ai_generation_charges_once_after_free_quota_and_failed_provider_is_not_billed(db, monkeypatch, tmp_path):
    user = _user(db, 77)
    for index in range(20):
        db.add(AIDesign(user_id=user.id, image_url=f"/existing/{index}.png", style="agbada", occasion="wedding", model="test-model", is_saved=False))
    db.commit()
    monkeypatch.setattr(ai_designs.settings, "OPENAI_API_KEY", "test-provider-key")
    monkeypatch.setattr(ai_designs.settings, "AI_DESIGN_STORAGE_DIR", tmp_path)
    output = io.BytesIO()
    Image.new("RGB", (12, 12), color="gold").save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    calls = {"count": 0}

    class GoodImages:
        def edit(self, **kwargs):
            calls["count"] += 1
            return SimpleNamespace(data=[SimpleNamespace(b64_json=encoded)])

    class GoodOpenAI:
        def __init__(self, *, api_key):
            self.images = GoodImages()

    monkeypatch.setattr(ai_designs, "OpenAI", GoodOpenAI)
    def generate(key):
        return ai_designs.generate_fabric_designs(
            request=SimpleNamespace(base_url="https://api.example/"),
            fabric_image=_upload(), style="agbada", occasion="wedding", notes=None,
            count=1, idempotency_key=key, current_user=user, db=db,
        )

    first = generate("billing-key-001")
    replay = generate("billing-key-001")
    assert first.designs[0].id == replay.designs[0].id
    assert calls["count"] == 1
    assert db.query(Wallet).filter_by(user_id=user.id).one().balance_kobo == 490_000
    assert db.query(WalletTransaction).filter_by(user_id=user.id, transaction_type="ai_generation").count() == 1

    provider_response = httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com/v1/images/edits"), headers={"x-request-id": "safe-test"})
    provider_error = APIStatusError("provider failed", response=provider_response, body={"code": "insufficient_quota"})

    class FailedImages:
        def edit(self, **kwargs):
            raise provider_error

    class FailedOpenAI:
        def __init__(self, *, api_key):
            self.images = FailedImages()

    monkeypatch.setattr(ai_designs, "OpenAI", FailedOpenAI)
    with pytest.raises(HTTPException) as failed:
        generate("billing-key-002")
    assert failed.value.status_code == 503
    assert db.query(Wallet).filter_by(user_id=user.id).one().balance_kobo == 490_000
    pricing = ai_designs.get_generation_pricing(db, user)
    assert pricing["successful_generations"] == 21
    assert pricing["free_remaining"] == 0
    assert pricing["next_generation_cost_kobo"] == 10_000
    failed_batch = db.query(ai_designs.AIGenerationBatch).filter_by(user_id=user.id, idempotency_key="billing-key-002").one()
    assert failed_batch.status == "failed" and failed_batch.charged_kobo == 0
