"""PostgreSQL-only accounting integration checks.

Run against a freshly migrated disposable database by setting
FINANCIAL_TEST_DATABASE_URL. Tests never create or migrate a database.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.models.financial_ledger import FinancialPosting
from app.models.commission import CommissionSettlement
from app.models.user import User
from app.services.financial_ledger_service import (
    account_balance_kobo,
    post_balanced_transaction,
    record_order_payment_allocation,
    release_provider_earnings,
)
from app.services.commission_service import create_settlement


_raw_url = os.getenv("FINANCIAL_TEST_DATABASE_URL")
if not _raw_url:
    pytest.skip("Set FINANCIAL_TEST_DATABASE_URL to a disposable migrated PostgreSQL database.", allow_module_level=True)
_url = make_url(_raw_url)
if not _url.database or not _url.database.startswith("naija_ai_tailor_phase5_test"):
    raise RuntimeError("Refusing to use a non-disposable PostgreSQL database for financial integration tests.")
_engine = create_engine(_url, pool_pre_ping=True)


@pytest.fixture
def db():
    connection = _engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, autoflush=False, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


def test_postgresql_combined_order_split_and_release_reconciles_exactly(db):
    suffix = uuid4().hex[:12]
    customer = User(phone_number=f"+2348{suffix}", password_hash="test-only", is_active=True)
    seller = User(phone_number=f"+2349{suffix}", password_hash="test-only", is_active=True)
    tailor = User(phone_number=f"+2347{suffix}", password_hash="test-only", is_active=True)
    db.add_all([customer, seller, tailor]); db.flush()

    # ₦10,000 marketplace items + ₦20,000 tailoring service.
    record_order_payment_allocation(db, payment_reference=f"pg-combined-{suffix}", customer_id=customer.id,
        allocations=[
            {"provider_user_id": seller.id, "gross_kobo": 1_000_000, "commission_kobo": 20_000},
            {"provider_user_id": tailor.id, "gross_kobo": 2_000_000, "commission_kobo": 60_000},
        ], payment_method="paystack", source_type="combined_checkout", source_id=1, total_kobo=3_000_000)
    assert account_balance_kobo(db, "provider_pending_earnings", seller.id) == 980_000
    assert account_balance_kobo(db, "provider_pending_earnings", tailor.id) == 1_940_000
    assert account_balance_kobo(db, "platform_pending_commission") == 80_000
    assert account_balance_kobo(db, "pending_order_funds") == 0

    release_provider_earnings(db, source_type="marketplace_order", source_id=100,
        provider_user_id=seller.id, net_kobo=980_000, commission_kobo=20_000,
        payment_source_type="combined_checkout", payment_source_id=1)
    release_provider_earnings(db, source_type="tailoring_quotation", source_id=200,
        provider_user_id=tailor.id, net_kobo=1_940_000, commission_kobo=60_000,
        payment_source_type="combined_checkout", payment_source_id=1)
    assert account_balance_kobo(db, "provider_available_earnings", seller.id) == 980_000
    assert account_balance_kobo(db, "provider_available_earnings", tailor.id) == 1_940_000
    assert account_balance_kobo(db, "platform_earned_commission") == 80_000
    assert account_balance_kobo(db, "provider_pending_earnings", seller.id) == 0
    assert account_balance_kobo(db, "provider_pending_earnings", tailor.id) == 0
    debits, credits = db.query(func.sum(FinancialPosting.debit_kobo), func.sum(FinancialPosting.credit_kobo)).one()
    assert debits == credits


def test_postgresql_concurrent_settlement_reservations_cannot_overdraw_provider():
    suffix = uuid4().hex[:12]
    seed = Session(_engine)
    provider = User(phone_number=f"+2348{suffix}", password_hash="test-only", is_active=True)
    seed.add(provider)
    seed.flush()
    post_balanced_transaction(seed, reference=f"pg-payout-funds-{suffix}", idempotency_key=f"pg-payout-funds-{suffix}",
        source_type="test", source_id=provider.id, description="Seed payout concurrency balance", postings=[
            {"account_code": "platform_earned_commission", "debit_kobo": 10_000},
            {"account_code": "provider_available_earnings", "owner_user_id": provider.id, "credit_kobo": 10_000},
        ])
    provider_id = provider.id
    seed.commit()
    seed.close()

    barrier = Barrier(2)
    def request(index: int) -> str:
        session = Session(_engine, autoflush=False, expire_on_commit=False)
        try:
            barrier.wait(timeout=10)
            create_settlement(session, provider_type="seller", provider_user_id=provider_id,
                amount_kobo=10_000, idempotency_key=f"pg-payout-{suffix}-{index}",
                created_by=provider_id)
            session.commit()
            return "created"
        except Exception as exc:
            session.rollback()
            from fastapi import HTTPException
            if isinstance(exc, HTTPException) and exc.status_code == 409:
                return "rejected"
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(request, (1, 2)))
    assert sorted(outcomes) == ["created", "rejected"]
    check = Session(_engine)
    try:
        assert account_balance_kobo(check, "provider_available_earnings", provider_id) == 0
        assert account_balance_kobo(check, "settlement_liability", provider_id) == 10_000
        assert check.query(CommissionSettlement).filter_by(provider_user_id=provider_id).count() == 1
        debit, credit = check.query(func.sum(FinancialPosting.debit_kobo), func.sum(FinancialPosting.credit_kobo)).one()
        assert debit == credit
    finally:
        check.close()


@pytest.fixture(scope="session", autouse=True)
def _dispose_engine():
    yield
    _engine.dispose()
