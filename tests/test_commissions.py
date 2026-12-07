from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.commission import CommissionRecord, CommissionLedgerEntry
from app.models.platform import PlatformSetting
from app.models.user import User
from app.services.commission_service import (
    apply_refund_adjustment,
    calculate_commission_kobo,
    create_settlement,
    mark_commission_paid,
    provider_earnings,
    snapshot_order_commission,
)
from app.services.financial_ledger_service import post_balanced_transaction, account_balance_kobo


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _user(db):
    row = User(phone_number="+2348000012345", password_hash="unused", is_active=True)
    db.add(row)
    db.flush()
    return row


def test_integer_kobo_half_up_rounding():
    assert calculate_commission_kobo(1_000, 200) == 20
    assert calculate_commission_kobo(1, 5_000) == 1
    assert calculate_commission_kobo(0, 300) == 0
    with pytest.raises(ValueError):
        calculate_commission_kobo(-1, 200)


def test_payment_snapshot_is_idempotent_and_collection_is_disabled(db):
    provider = _user(db)
    record = snapshot_order_commission(db, SimpleNamespace(id=42, seller_id=provider.id, subtotal="1234.56", order_number="ORD-42", currency="NGN"))
    replay = snapshot_order_commission(db, SimpleNamespace(id=42, seller_id=provider.id, subtotal="9999.00", order_number="ORD-42", currency="NGN"))
    assert replay.id == record.id
    assert record.gross_kobo == 123456
    assert record.rate_bps == 200
    assert record.commission_kobo == 2469
    assert record.collection_enabled is False
    assert record.status == "pending_payment"
    assert db.query(CommissionLedgerEntry).count() == 1
    earnings = provider_earnings(db, provider.id)
    assert earnings["gross_kobo"] == 0
    assert earnings["pending_payment_gross_kobo"] == 123456


def test_paid_commission_snapshot_does_not_claim_collection(db):
    provider = _user(db)
    record = snapshot_order_commission(db, SimpleNamespace(id=43, seller_id=provider.id, subtotal="100.00", order_number="ORD-43", currency="NGN"))
    assert mark_commission_paid(db, source_type="marketplace_order", source_id=43).id == record.id
    earnings = provider_earnings(db, provider.id)
    assert earnings["gross_kobo"] == 10000
    assert earnings["expected_commission_kobo"] == 200
    assert earnings["available_earnings_kobo"] == 0
    assert earnings["unsettled_gross_kobo"] == 10000


def test_partial_then_full_refund_adjustments_and_replay(db):
    provider = _user(db)
    record = snapshot_order_commission(db, SimpleNamespace(id=51, seller_id=provider.id, subtotal="100.00", order_number="ORD-51", currency="NGN"))
    mark_commission_paid(db, source_type="marketplace_order", source_id=51)
    partial = apply_refund_adjustment(db, record.id, 2500, "refund-event-0001")
    assert partial.refunded_commission_kobo == 50
    assert partial.status == "partially_refunded"
    assert apply_refund_adjustment(db, record.id, 2500, "refund-event-0001").refunded_gross_kobo == 2500
    full = apply_refund_adjustment(db, record.id, 7500, "refund-event-0002")
    assert full.refunded_gross_kobo == 10000
    assert full.refunded_commission_kobo == full.commission_kobo == 200
    assert full.status == "refunded"
    with pytest.raises(HTTPException) as exc:
        apply_refund_adjustment(db, record.id, 1, "refund-event-0003")
    assert exc.value.status_code == 409


def test_settlement_creation_is_idempotent_and_rejects_conflicting_replay(db):
    provider = _user(db)
    post_balanced_transaction(db, reference="earned-provider-funds", idempotency_key="earned-provider-funds",
        source_type="test", source_id=provider.id, description="Seed verified available earnings", postings=[
            {"account_code": "platform_earned_commission", "debit_kobo": 20000},
            {"account_code": "provider_available_earnings", "owner_user_id": provider.id, "credit_kobo": 20000},
        ])
    first = create_settlement(db, provider_type="seller", provider_user_id=provider.id, amount_kobo=10000,
        idempotency_key="settlement-0001", created_by=provider.id)
    replay = create_settlement(db, provider_type="seller", provider_user_id=provider.id, amount_kobo=10000,
        idempotency_key="settlement-0001", created_by=provider.id)
    assert replay.id == first.id
    with pytest.raises(HTTPException) as exc:
        create_settlement(db, provider_type="seller", provider_user_id=provider.id, amount_kobo=20000,
            idempotency_key="settlement-0001", created_by=provider.id)
    assert exc.value.status_code == 409
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 10000
    assert account_balance_kobo(db, "settlement_liability", provider.id) == 10000


def test_settlement_cannot_exceed_released_earnings(db):
    provider = _user(db)
    with pytest.raises(HTTPException) as exc:
        create_settlement(db, provider_type="seller", provider_user_id=provider.id, amount_kobo=1,
            idempotency_key="settlement-no-funds", created_by=provider.id)
    assert exc.value.status_code == 409
