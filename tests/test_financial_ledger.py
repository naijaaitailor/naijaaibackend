import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.financial_ledger import FinancialPosting, FinancialTransaction
from app.models.user import User
from app.services.financial_ledger_service import (
    account_balance_kobo,
    post_balanced_transaction,
    record_order_payment_allocation,
    release_provider_earnings,
)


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
    row = User(phone_number="+2348000099999", password_hash="not-used", is_active=True)
    db.add(row)
    db.flush()
    return row


def test_marketplace_allocation_and_completion_are_balanced_and_idempotent(db):
    seller = _user(db)
    record_order_payment_allocation(db, payment_reference="checkout-1", customer_id=10,
        allocations=[{"provider_user_id": seller.id, "gross_kobo": 1_000_000, "commission_kobo": 20_000}],
        payment_method="wallet", source_type="marketplace_checkout", source_id=1, total_kobo=1_000_000)
    assert account_balance_kobo(db, "provider_pending_earnings", seller.id) == 980_000
    assert account_balance_kobo(db, "platform_pending_commission") == 20_000
    count = db.query(FinancialTransaction).count()
    record_order_payment_allocation(db, payment_reference="checkout-1", customer_id=10,
        allocations=[{"provider_user_id": seller.id, "gross_kobo": 1_000_000, "commission_kobo": 20_000}],
        payment_method="wallet", source_type="marketplace_checkout", source_id=1, total_kobo=1_000_000)
    assert db.query(FinancialTransaction).count() == count

    release_provider_earnings(db, source_type="marketplace_order", source_id=77,
        provider_user_id=seller.id, net_kobo=980_000, commission_kobo=20_000,
        payment_source_type="marketplace_checkout", payment_source_id=1)
    release_provider_earnings(db, source_type="marketplace_order", source_id=77,
        provider_user_id=seller.id, net_kobo=980_000, commission_kobo=20_000,
        payment_source_type="marketplace_checkout", payment_source_id=1)
    assert account_balance_kobo(db, "provider_pending_earnings", seller.id) == 0
    assert account_balance_kobo(db, "provider_available_earnings", seller.id) == 980_000
    assert account_balance_kobo(db, "platform_pending_commission") == 0
    assert account_balance_kobo(db, "platform_earned_commission") == 20_000
    totals = db.query(func.sum(FinancialPosting.debit_kobo), func.sum(FinancialPosting.credit_kobo)).one()
    assert totals[0] == totals[1]


def test_ledger_rejects_unbalanced_and_conflicting_replay(db):
    with pytest.raises(HTTPException) as exc:
        post_balanced_transaction(db, reference="bad", idempotency_key="bad", source_type="test", source_id=1,
            description="bad", postings=[{"account_code": "a", "debit_kobo": 100}, {"account_code": "b", "credit_kobo": 99}])
    assert exc.value.status_code == 422
    args = dict(reference="ref-1", idempotency_key="idem-1", source_type="test", source_id=1,
        description="balanced", postings=[{"account_code": "a", "debit_kobo": 100}, {"account_code": "b", "credit_kobo": 100}])
    post_balanced_transaction(db, **args)
    with pytest.raises(HTTPException) as replay:
        post_balanced_transaction(db, **{**args, "postings": [{"account_code": "a", "debit_kobo": 101}, {"account_code": "b", "credit_kobo": 101}]})
    assert replay.value.status_code == 409
