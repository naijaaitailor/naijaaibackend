import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.commission import CommissionRecord
from app.models.financial_ledger import FinancialPosting, FinancialRefund
from app.models.provider_finance import ProviderReceivable
from app.models.user import User
from app.models.wallet import Wallet
from app.services.financial_ledger_service import record_order_payment_allocation, record_wallet_funding, account_balance_kobo, release_provider_earnings
from app.services.commission_service import create_settlement
from app.services.provider_payout_service import apply_verified_transfer_state
from app.services.refund_service import approve_refund, apply_paystack_refund_event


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


def _users(db):
    customer = User(phone_number="+2348000010001", password_hash="unused", is_active=True)
    provider = User(phone_number="+2348000010002", password_hash="unused", is_active=True)
    db.add_all([customer, provider]); db.flush()
    wallet = Wallet(user_id=customer.id, wallet_number="820000000001", currency="NGN", balance_kobo=0)
    db.add(wallet); db.flush()
    commission = CommissionRecord(source_type="marketplace_order", source_id=8, provider_type="seller",
        provider_user_id=provider.id, gross_kobo=10000, rate_bps=200, commission_kobo=200,
        refunded_gross_kobo=0, refunded_commission_kobo=0, collection_enabled=False,
        status="uncollected", snapshot={})
    db.add(commission); db.flush()
    record_wallet_funding(db, reference="wallet-topup", transaction_id=customer.id,
        owner_user_id=customer.id, amount_kobo=10000)
    record_order_payment_allocation(db, payment_reference="paid-checkout", customer_id=customer.id,
        allocations=[{"provider_user_id": provider.id, "gross_kobo": 10000, "commission_kobo": 200}],
        payment_method="wallet", source_type="marketplace_checkout", source_id=19, total_kobo=10000)
    db.flush()
    refund = FinancialRefund(reference="NATREF1234567890123456789012345678901234", idempotency_key="refund-key-123",
        source_type="marketplace_order", source_id=8, payment_reference="paid-checkout", payment_method="wallet",
        customer_id=customer.id, provider_user_id=provider.id, commission_id=commission.id,
        amount_kobo=5000, status="requested", reason="Order problem", requested_by=customer.id)
    db.add(refund); db.flush()
    return customer, provider, wallet, commission, refund


def test_wallet_refund_credits_once_and_reverses_commission(db):
    customer, provider, wallet, commission, refund = _users(db)
    result = approve_refund(db, refund, admin_id=provider.id)
    assert result.status == "succeeded"
    assert wallet.balance_kobo == 5000
    assert commission.refunded_gross_kobo == 5000
    assert commission.refunded_commission_kobo == 100
    assert account_balance_kobo(db, "customer_wallet_liability", customer.id) == 5000
    assert account_balance_kobo(db, "provider_pending_earnings", provider.id) == 4900
    assert account_balance_kobo(db, "platform_pending_commission") == 100
    assert db.query(func.sum(FinancialPosting.debit_kobo)).scalar() == db.query(func.sum(FinancialPosting.credit_kobo)).scalar()
    replay = approve_refund(db, result, admin_id=provider.id)
    assert replay.status == "succeeded"
    assert wallet.balance_kobo == 5000


def test_paystack_refund_stays_pending_until_verified_event(db, monkeypatch):
    customer, provider, wallet, commission, refund = _users(db)
    refund.payment_method = "paystack"
    monkeypatch.setattr("app.services.refund_service.require_paystack_key", lambda: "sk_test_only")
    monkeypatch.setattr("app.services.refund_service.paystack_request", lambda *a, **k: {"status": "pending", "id": 44})
    result = approve_refund(db, refund, admin_id=provider.id)
    assert result.status == "provider_pending"
    assert wallet.balance_kobo == 0
    assert commission.refunded_gross_kobo == 0
    official_event = {
        "transaction_reference": refund.payment_reference, "refund_reference": None,
        "amount": str(refund.amount_kobo), "currency": "NGN", "status": "processed",
    }
    result = apply_paystack_refund_event(db, event="refund.processed", data=official_event)
    assert result.status == "succeeded"
    assert wallet.balance_kobo == 0
    assert commission.refunded_gross_kobo == 5000
    replay = apply_paystack_refund_event(db, event="refund.processed", data=official_event)
    assert replay.status == "succeeded"
    assert commission.refunded_gross_kobo == 5000


def test_paystack_refund_event_amount_mismatch_is_rejected(db, monkeypatch):
    _, provider, _, _, refund = _users(db)
    refund.payment_method = "paystack"
    monkeypatch.setattr("app.services.refund_service.require_paystack_key", lambda: "sk_test_only")
    monkeypatch.setattr("app.services.refund_service.paystack_request", lambda *a, **k: {"status": "pending", "id": 44})
    approve_refund(db, refund, admin_id=provider.id)
    with pytest.raises(HTTPException) as exc:
        apply_paystack_refund_event(db, event="refund.processed", data={
            "transaction_reference": refund.payment_reference, "amount": refund.amount_kobo - 1,
            "currency": "NGN", "status": "processed",
        })
    assert exc.value.status_code == 409
    assert refund.status == "provider_pending"


def test_live_paystack_refund_is_rejected(db, monkeypatch):
    _, provider, _, _, refund = _users(db)
    refund.payment_method = "paystack"
    monkeypatch.setattr("app.services.refund_service.require_paystack_key", lambda: "sk_live_redacted")
    with pytest.raises(HTTPException) as exc:
        approve_refund(db, refund, admin_id=provider.id)
    assert exc.value.status_code == 503
    assert refund.status == "requested"


def test_refund_after_settled_provider_payout_creates_reviewable_receivable(db, monkeypatch):
    customer, provider, wallet, commission, refund = _users(db)
    release_provider_earnings(db, source_type="marketplace_order", source_id=8,
        provider_user_id=provider.id, net_kobo=9800, commission_kobo=200,
        payment_source_type="marketplace_checkout", payment_source_id=19)
    settlement = create_settlement(db, provider_type="seller", provider_user_id=provider.id,
        amount_kobo=9800, idempotency_key="post-refund-payout-1", created_by=provider.id)
    settlement.reference = "NATXFER_already_paid"
    settlement.status = "transfer_pending"
    db.flush()
    apply_verified_transfer_state(db, event="transfer.success", data={
        "reference": settlement.reference, "amount": 9800, "currency": "NGN",
        "id": 555, "status": "success",
    })
    refund.amount_kobo = 10000
    refund.payment_method = "paystack"
    monkeypatch.setattr("app.services.refund_service.require_paystack_key", lambda: "sk_test_only")
    monkeypatch.setattr("app.services.refund_service.paystack_request", lambda *a, **k: {"status": "pending", "id": 44})
    assert approve_refund(db, refund, admin_id=provider.id).status == "provider_pending"
    complete = apply_paystack_refund_event(db, event="refund.processed", data={
        "reference": refund.reference, "transaction_reference": refund.payment_reference,
        "amount": refund.amount_kobo, "status": "processed",
    })
    assert complete.status == "succeeded"
    receivable = db.query(ProviderReceivable).filter_by(source_type="refund", source_id=refund.id).one()
    assert receivable.status == "pending_review"
    assert receivable.outstanding_amount_kobo == 9800
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 0
    assert wallet.balance_kobo == 0
    assert db.query(func.sum(FinancialPosting.debit_kobo)).scalar() == db.query(func.sum(FinancialPosting.credit_kobo)).scalar()
