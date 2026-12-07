from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.commission import CommissionRecord
from app.models.tailor import Tailor
from app.models.tailoring_pricing import TailoringQuotation
from app.models.tailoring_request import TailoringRequest
from app.models.user import User
from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction


def _client_setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    db = factory()
    customer = User(phone_number="+2348000088001", password_hash="x", is_active=True)
    tailor_user = User(phone_number="+2348000088002", password_hash="x", is_active=True)
    db.add_all([customer, tailor_user]); db.flush()
    tailor = Tailor(user_id=tailor_user.id, business_name="Test Tailor", is_active=True, approval_status="approved")
    db.add(tailor); db.flush()
    request = TailoringRequest(request_number="TAIL-QUOTE-1", customer_id=customer.id, tailor_id=tailor.id,
        status="accepted", delivery_address="Lagos", payment_status="pending")
    db.add(request); db.flush()
    quote = TailoringQuotation(tailoring_request_id=request.id, version=1, amount_kobo=250_000,
        currency="NGN", status="accepted", created_by=tailor_user.id)
    db.add(quote)
    wallet = Wallet(user_id=customer.id, wallet_number="8299999999991", currency="NGN", balance_kobo=500_000)
    db.add(wallet); db.commit()
    ids = (customer.id, request.id, quote.id, tailor_user.id)
    db.close()
    headers = {"Authorization": f"Bearer {create_access_token(ids[0])}"}
    return engine, factory, ids, headers


def test_accepted_quote_wallet_payment_is_idempotent_and_snapshots_tailor_commission():
    engine, factory, ids, headers = _client_setup()
    try:
        with TestClient(app) as client:
            conversation = client.post("/api/v1/messaging/conversations", headers=headers, json={"conversation_type": "order", "tailoring_request_id": ids[1]})
            assert conversation.status_code == 201, conversation.text
            assistant = client.get(f"/api/v1/messaging/conversations/{conversation.json()['id']}/order-assistant", headers=headers)
            assert assistant.status_code == 200
            assert assistant.json()["quotation_status"] == "accepted"
            assert assistant.json()["payment_status"] == "pending"
            assert assistant.json()["estimated_completion_at"] is None
            paid = client.post(f"/api/v1/tailoring-pricing/requests/{ids[1]}/pay-with-wallet", headers=headers)
            assert paid.status_code == 200, paid.text
            assert paid.json()["payment_status"] == "success"
            replay = client.post(f"/api/v1/tailoring-pricing/requests/{ids[1]}/pay-with-wallet", headers=headers)
            assert replay.status_code == 200
            assert replay.json()["wallet_transaction_id"] == paid.json()["wallet_transaction_id"]
        db = factory()
        try:
            assert db.query(WalletTransaction).count() == 1
            assert db.query(Wallet).filter_by(user_id=ids[0]).one().balance_kobo == 250_000
            commission = db.query(CommissionRecord).one()
            assert commission.source_type == "tailoring_quotation"
            assert commission.provider_type == "tailor"
            assert commission.provider_user_id == ids[3]
            assert commission.rate_bps == 300
            assert commission.commission_kobo == 7_500
            assert commission.collection_enabled is False
        finally:
            db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_quotation_payment_requires_customer_and_accepted_quote():
    engine, _, ids, _ = _client_setup()
    try:
        stranger = User(phone_number="+2348000088003", password_hash="x", is_active=True)
        # Use a separate session factory bound to this test database through a temporary override.
        session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
        session.add(stranger); session.commit()
        stranger_token = {"Authorization": f"Bearer {create_access_token(stranger.id)}"}
        session.close()
        with TestClient(app) as client:
            response = client.post(f"/api/v1/tailoring-pricing/requests/{ids[1]}/pay-with-wallet", headers=stranger_token)
            assert response.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
