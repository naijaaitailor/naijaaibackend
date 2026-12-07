from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.models.commission import CommissionSettlement
from app.models.financial_ledger import FinancialPosting
from app.models.provider_finance import ProviderBankAccount, ProviderReceivable
from app.models.user import User
from app.services.financial_ledger_service import (
    account_balance_kobo,
    post_balanced_transaction,
    record_order_payment_allocation,
    record_paystack_processing_fee,
    release_provider_earnings,
)
from app.services.provider_bank_service import bank_account_view, decrypt_account_number, encrypt_account_number
from app.services.provider_payout_service import apply_verified_transfer_state, initiate_settlement_transfer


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


def _seed_settlement(db):
    provider = User(phone_number="+2348000003456", password_hash="x")
    db.add(provider)
    db.flush()
    post_balanced_transaction(db, reference="seed-payout-funds", idempotency_key="seed-payout-funds",
        source_type="test", source_id=provider.id, description="Seed provider available balance", postings=[
            {"account_code": "platform_earned_commission", "debit_kobo": 20_000},
            {"account_code": "provider_available_earnings", "owner_user_id": provider.id, "credit_kobo": 20_000},
        ])
    bank = ProviderBankAccount(user_id=provider.id, bank_code="001", bank_name="Test Bank",
        account_name="Test Provider", account_number_ciphertext=encrypt_account_number("0123456789"),
        account_number_last4="6789", recipient_code="RCP_test", status="verified")
    db.add(bank)
    db.flush()
    settlement = CommissionSettlement(provider_type="seller", provider_user_id=provider.id,
        amount_kobo=10_000, status="pending", idempotency_key="payout-idem-001",
        created_by=provider.id)
    db.add(settlement)
    db.flush()
    from app.services.financial_ledger_service import post_balanced_transaction as post
    post(db, reference=f"settlement:{settlement.id}:reserve", idempotency_key=f"settlement:{settlement.id}:reserve",
        source_type="provider_settlement", source_id=settlement.id, description="Reserve test payout", postings=[
            {"account_code": "provider_available_earnings", "owner_user_id": provider.id, "debit_kobo": 10_000},
            {"account_code": "settlement_liability", "owner_user_id": provider.id, "credit_kobo": 10_000},
        ])
    return provider, settlement


def test_account_numbers_are_encrypted_and_only_last_four_are_serialized(db):
    encrypted = encrypt_account_number("0123456789")
    assert encrypted != "0123456789"
    assert decrypt_account_number(encrypted) == "0123456789"
    provider = User(phone_number="+2348000003457", password_hash="x")
    db.add(provider)
    db.flush()
    bank = ProviderBankAccount(user_id=provider.id, bank_code="001", bank_name="Bank",
        account_name="Owner", account_number_ciphertext=encrypted, account_number_last4="6789",
        recipient_code="RCP_safe")
    db.add(bank)
    db.flush()
    result = bank_account_view(bank)
    assert result["account_number_masked"] == "******6789"
    assert "account_number" not in result
    assert encrypted not in result.values()


def test_dedicated_bank_key_encrypts_new_rows_and_reads_legacy_rows_without_reencrypting(monkeypatch):
    import base64
    import hashlib
    from cryptography.fernet import Fernet

    monkeypatch.setattr(settings, "DEBUG", True)
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "historic-jwt-secret")
    monkeypatch.setattr(settings, "BANK_ACCOUNT_ENCRYPTION_KEY", "dedicated-bank-key-" + "x" * 40)
    legacy_key = base64.urlsafe_b64encode(
        hashlib.sha256(b"naija-provider-bank-v1:historic-jwt-secret").digest()
    )
    legacy_ciphertext = Fernet(legacy_key).encrypt(b"0123456789").decode()
    assert decrypt_account_number(legacy_ciphertext) == "0123456789"
    new_ciphertext = encrypt_account_number("1234567890")
    dedicated_key = base64.urlsafe_b64encode(
        hashlib.sha256(("naija-provider-bank-v1:" + settings.BANK_ACCOUNT_ENCRYPTION_KEY).encode()).digest()
    )
    assert Fernet(dedicated_key).decrypt(new_ciphertext.encode()) == b"1234567890"


def test_bank_encryption_fails_closed_in_production_without_dedicated_key(monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", False)
    monkeypatch.setattr(settings, "BANK_ACCOUNT_ENCRYPTION_KEY", None)
    with pytest.raises(HTTPException) as exc:
        encrypt_account_number("0123456789")
    assert exc.value.status_code == 503


def test_payout_activation_is_off_by_default_and_does_not_call_provider(db, monkeypatch):
    _, settlement = _seed_settlement(db)
    monkeypatch.setattr(settings, "PAYSTACK_TRANSFERS_ENABLED", False)
    with pytest.raises(HTTPException) as exc:
        initiate_settlement_transfer(db, settlement.id)
    assert exc.value.status_code == 503
    assert settlement.status == "pending"
    assert settlement.reference is None


def test_live_payouts_remain_disabled_without_separate_live_approval(db, monkeypatch):
    _, settlement = _seed_settlement(db)
    monkeypatch.setattr(settings, "DEBUG", False)
    monkeypatch.setattr(settings, "PAYSTACK_TRANSFERS_ENABLED", True)
    monkeypatch.setattr(settings, "PAYSTACK_LIVE_TRANSFERS_ENABLED", False)
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", "sk_live_" + "x" * 32)
    with pytest.raises(HTTPException) as exc:
        initiate_settlement_transfer(db, settlement.id)
    assert exc.value.status_code == 503
    assert settlement.status == "pending"
    assert settlement.reference is None


def test_initiation_stays_pending_until_verified_success_and_reversal_is_balanced(db, monkeypatch):
    provider, settlement = _seed_settlement(db)
    monkeypatch.setattr(settings, "PAYSTACK_TRANSFERS_ENABLED", True)
    monkeypatch.setattr(settings, "DEBUG", True)
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", "sk_test_mock")
    import app.services.provider_payout_service as payout
    calls = []
    def mock_provider(*args, **kwargs):
        calls.append((args, kwargs))
        return {"id": 123, "transfer_code": "TRF_mock", "status": "success"}
    monkeypatch.setattr(payout, "paystack_request", mock_provider)
    initiated = initiate_settlement_transfer(db, settlement.id)
    assert calls[0][0] == ("POST", "/transfer")
    assert calls[0][1]["payload"]["amount"] == 10_000
    assert calls[0][1]["payload"]["recipient"] == "RCP_test"
    assert calls[0][1]["payload"]["reference"] == initiated.reference
    assert initiated.status == "transfer_pending"
    assert initiated.transfer_status == "success"
    assert initiate_settlement_transfer(db, settlement.id).status == "transfer_pending"
    assert len(calls) == 1
    assert account_balance_kobo(db, "settlement_liability", provider.id) == 10_000
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 10_000
    event = {"reference": initiated.reference, "amount": 10_000, "currency": "NGN", "id": 123, "status": "success"}
    complete = apply_verified_transfer_state(db, event="transfer.success", data=event)
    assert complete.status == "settled"
    assert account_balance_kobo(db, "settlement_liability", provider.id) == 0
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 10_000
    again = apply_verified_transfer_state(db, event="transfer.success", data=event)
    assert again.status == "settled"
    reversed_event = {**event, "status": "reversed"}
    restored = apply_verified_transfer_state(db, event="transfer.reversed", data=reversed_event)
    assert restored.status == "reversed"
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 20_000
    debit, credit = db.query(func.sum(FinancialPosting.debit_kobo), func.sum(FinancialPosting.credit_kobo)).one()
    assert debit == credit


def test_failed_payout_releases_reserved_earnings_once(db):
    provider, settlement = _seed_settlement(db)
    settlement.reference = "NATXFER_fail_once"
    settlement.status = "transfer_pending"
    db.flush()
    row = apply_verified_transfer_state(db, event="transfer.failed", data={
        "reference": settlement.reference, "amount": settlement.amount_kobo, "currency": "NGN", "status": "failed",
    })
    assert row.status == "failed"
    assert account_balance_kobo(db, "settlement_liability", provider.id) == 0
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 20_000
    apply_verified_transfer_state(db, event="transfer.failed", data={
        "reference": settlement.reference, "amount": settlement.amount_kobo, "currency": "NGN", "status": "failed",
    })
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 20_000


def test_payout_webhook_must_match_amount_and_currency(db):
    _, settlement = _seed_settlement(db)
    settlement.reference = "NATXFER_validation"
    settlement.status = "transfer_pending"
    db.flush()
    with pytest.raises(HTTPException) as exc:
        apply_verified_transfer_state(db, event="transfer.success", data={
            "reference": settlement.reference, "amount": 1, "currency": "NGN",
        })
    assert exc.value.status_code == 409


def test_approved_provider_receivable_is_recovered_from_future_earnings(db):
    provider = User(phone_number="+2348000003458", password_hash="x")
    db.add(provider)
    db.flush()
    record_order_payment_allocation(db, payment_reference="recover-payment", customer_id=provider.id,
        allocations=[{"provider_user_id": provider.id, "gross_kobo": 30_000, "commission_kobo": 1_000}],
        payment_method="paystack", source_type="test_payment", source_id=88, total_kobo=30_000)
    receivable = ProviderReceivable(provider_user_id=provider.id, source_type="refund", source_id=88,
        original_amount_kobo=5_000, outstanding_amount_kobo=5_000, status="approved")
    db.add(receivable)
    db.flush()
    post_balanced_transaction(db, reference="seed-provider-receivable", idempotency_key="seed-provider-receivable",
        source_type="refund", source_id=88, description="Seed provider receivable", postings=[
            {"account_code": "provider_recovery_receivable", "owner_user_id": provider.id, "debit_kobo": 5_000},
            {"account_code": "paystack_clearing", "credit_kobo": 5_000},
        ])
    release_provider_earnings(db, source_type="marketplace_order", source_id=90,
        provider_user_id=provider.id, net_kobo=29_000, commission_kobo=1_000,
        payment_source_type="test_payment", payment_source_id=88)
    assert receivable.outstanding_amount_kobo == 0
    assert receivable.status == "recovered"
    assert account_balance_kobo(db, "provider_available_earnings", provider.id) == 24_000
    assert account_balance_kobo(db, "provider_recovery_receivable", provider.id) == 0


def test_processing_fee_is_an_expense_not_customer_commission(db):
    record_paystack_processing_fee(db, reference="fee-ref", source_type="checkout", source_id=7, fee_kobo=125)
    assert account_balance_kobo(db, "payment_processing_fee_expense") == -125
    assert account_balance_kobo(db, "paystack_clearing") == 125
    debit, credit = db.query(func.sum(FinancialPosting.debit_kobo), func.sum(FinancialPosting.credit_kobo)).one()
    assert debit == credit == 125
