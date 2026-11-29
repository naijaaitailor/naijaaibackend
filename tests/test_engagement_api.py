from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import subscriptions
from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.models.engagement import AIDesign
from app.models.user import User
from app.models.wallet import Wallet


def test_design_history_support_and_subscription_contracts(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    db = session_factory()
    user = User(phone_number="+2348000000101", password_hash=hash_password("fixture-password"), is_phone_verified=True, email="maker@example.com")
    admin = User(phone_number="+2348000000102", password_hash=hash_password("fixture-password"), is_phone_verified=True, is_admin=True, email="admin@example.com")
    db.add_all([user, admin])
    db.flush()
    db.add_all([
        Wallet(user_id=user.id, wallet_number=f"82{user.id:011d}", currency="NGN", balance_kobo=0),
        Wallet(user_id=admin.id, wallet_number=f"82{admin.id:011d}", currency="NGN", balance_kobo=0),
    ])
    design = AIDesign(user_id=user.id, image_url="/media/ai-designs/1/test.png", style="agbada", occasion="wedding", model="fixture-model", is_saved=False)
    db.add(design)
    db.commit()
    design_id = design.id
    db.close()

    monkeypatch.setattr(subscriptions, "paystack_request", lambda method, path, *, payload=None: (
        {"authorization_url": "https://checkout.test.invalid/fixture"}
        if path == "/transaction/initialize"
        else {"reference": path.rsplit("/", 1)[-1], "currency": "NGN", "amount": 250000, "status": "success"}
    ))
    try:
        with TestClient(app) as client:
            user_login = client.post("/api/v1/auth/login", json={"phone_number": "+2348000000101", "password": "fixture-password"})
            admin_login = client.post("/api/v1/auth/login", json={"phone_number": "+2348000000102", "password": "fixture-password"})
            user_auth = {"Authorization": f"Bearer {user_login.json()['access_token']}"}
            admin_auth = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

            saved = client.patch(f"/api/v1/ai-designs/history/{design_id}", headers=user_auth, json={"is_saved": True})
            assert saved.status_code == 200 and saved.json()["is_saved"] is True
            history = client.get("/api/v1/ai-designs/history?saved_only=true", headers=user_auth)
            assert history.status_code == 200 and history.json()[0]["id"] == design_id

            contact = client.post("/api/v1/support/messages", json={
                "name": "Test Visitor", "email": "visitor@example.com", "subject": "Order question", "message": "Please help with a test order status.",
            })
            assert contact.status_code == 201, contact.text
            message_id = contact.json()["id"]
            inbox = client.get("/api/v1/support/messages", headers=admin_auth)
            assert inbox.status_code == 200 and any(message["id"] == message_id for message in inbox.json())
            resolved = client.patch(f"/api/v1/support/messages/{message_id}", headers=admin_auth, json={"status": "resolved"})
            assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"

            created_plan = client.post("/api/v1/subscriptions/plans", headers=admin_auth, json={
                "name": "Fixture Maker", "slug": "fixture-maker", "description": "test only", "price_kobo": 250000,
                "billing_interval": "monthly", "duration_days": 30, "features": ["Fixture feature"],
            })
            assert created_plan.status_code == 201, created_plan.text
            plans = client.get("/api/v1/subscriptions/plans")
            assert plans.status_code == 200 and plans.json()[0]["slug"] == "fixture-maker"
            purchase = client.post("/api/v1/subscriptions/purchase", headers=user_auth, json={"plan_id": created_plan.json()["id"], "email": "maker@example.com"})
            assert purchase.status_code == 201 and purchase.json()["status"] == "pending"
            verified = client.get(f"/api/v1/subscriptions/verify/{purchase.json()['reference']}", headers=user_auth)
            assert verified.status_code == 200 and verified.json()["status"] == "active", verified.text
            mine = client.get("/api/v1/subscriptions/me", headers=user_auth)
            assert mine.status_code == 200 and mine.json()[0]["plan_id"] == created_plan.json()["id"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()

