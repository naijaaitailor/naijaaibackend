from io import BytesIO
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.tailor import Tailor
from app.models.tailoring_pricing import TailoringPriceRule
from app.models.tailoring_request import TailoringRequest
from app.models.user import User


def _setup(monkeypatch, tmp_path):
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
    monkeypatch.setattr(settings, "TAILOR_PORTFOLIO_STORAGE_DIR", tmp_path / "portfolio")
    db = factory()
    customer = User(phone_number="+2348000088001", password_hash="unused", is_active=True)
    tailor_user = User(phone_number="+2348000088002", password_hash="unused", is_active=True)
    admin = User(phone_number="+2348000088003", password_hash="unused", is_active=True, is_admin=True)
    db.add_all([customer, tailor_user, admin]); db.flush()
    tailor = Tailor(user_id=tailor_user.id, business_name="Studio One", state="Lagos", is_active=True, approval_status="approved",
        business_latitude=6.6018, business_longitude=3.3515)
    db.add(tailor)
    rule = TailoringPriceRule(state="Lagos", garment_type="agbada", material_type="ankara", complexity="medium",
        labor_min_kobo=80_000, labor_max_kobo=100_000, delivery_min_kobo=1_000, delivery_max_kobo=2_000,
        delivery_rate_kobo_per_km=10_000, active=True, updated_by=admin.id)
    db.add(rule); db.flush()
    tailor_id = tailor.id
    for i in range(12):
        db.add(TailoringRequest(request_number=f"PH4-{i:04}", customer_id=customer.id, tailor_id=tailor.id,
            delivery_address="Lagos", status="completed", payment_status="success", payment_amount_kobo=80_000 + i * 1_000,
            garment_type="agbada", material_type="ankara", complexity="medium"))
    db.commit()
    headers = {role: {"Authorization": f"Bearer {create_access_token(row.id)}"} for role, row in
        (("customer", customer), ("tailor", tailor_user), ("admin", admin))}
    db.close()
    return engine, factory, tailor_id, headers


def test_portfolio_media_is_hidden_until_moderated(monkeypatch, tmp_path):
    engine, _, tailor_id, headers = _setup(monkeypatch, tmp_path)
    image_buffer = BytesIO()
    Image.new("RGB", (8, 8), "red").save(image_buffer, format="PNG")
    try:
        with TestClient(app) as client:
            created = client.post("/api/v1/tailors/me/portfolio", headers=headers["tailor"],
                data={"title": "Ceremony set", "category": "Traditional", "specializations": ["Aso Oke"]},
                files=[("files", ("garment.png", image_buffer.getvalue(), "image/png"))])
            assert created.status_code == 201, created.text
            image_url = created.json()["images"][0]["url"]
            assert client.get(image_url).status_code == 404
            assert client.get(f"/api/v1/tailors/{tailor_id}/portfolio").json()["entries"] == []
            entry_id = created.json()["id"]
            approved = client.patch(f"/api/v1/tailors/admin/portfolio/{entry_id}/moderation?status=approved", headers=headers["admin"])
            assert approved.status_code == 200, approved.text
            assert client.get(image_url).status_code == 200
            listing = client.get(f"/api/v1/tailors/{tailor_id}/portfolio").json()
            assert listing["entries"][0]["title"] == "Ceremony set"
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_price_estimate_uses_verified_history_and_configured_distance_delivery(monkeypatch, tmp_path):
    engine, _, tailor_id, headers = _setup(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/tailoring-pricing/estimate", headers=headers["customer"], json={
                "state": "Lagos", "garment_type": "agbada", "material_type": "ankara", "complexity": "medium",
                "tailor_id": tailor_id, "customer_latitude": 6.6, "customer_longitude": 3.35,
            })
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["source"] == "verified_historical_prices"
            assert result["historical_sample_count"] == 12
            assert result["labor_min_kobo"] == 82_000 and result["labor_max_kobo"] == 88_000
            assert result["distance_km"] > 0
            assert result["delivery_min_kobo"] > 1_000
            assert result["total_min_kobo"] == result["labor_min_kobo"] + result["delivery_min_kobo"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_tailor_progress_requires_payment_authorization_and_follows_order(monkeypatch, tmp_path):
    engine, factory, tailor_id, headers = _setup(monkeypatch, tmp_path)
    db = factory()
    customer_id = db.query(User.id).filter_by(phone_number="+2348000088001").scalar()
    request = TailoringRequest(request_number="PH4-PROGRESS", customer_id=customer_id, tailor_id=tailor_id,
        delivery_address="Lagos", status="accepted", payment_status="success", payment_amount_kobo=90_000,
        garment_type="agbada", material_type="ankara", complexity="medium")
    db.add(request); db.commit(); request_id = request.id; db.close()
    try:
        with TestClient(app) as client:
            url = f"/api/v1/tailoring-requests/{request_id}/progress"
            eta = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
            first = client.patch(url, headers=headers["tailor"], json={"stage": "measurements_received", "estimated_completion_at": eta})
            assert first.status_code == 200, first.text
            assert first.json()["progress_stage"] == "measurements_received"
            assert first.json()["estimated_completion_at"] is not None
            assert first.json()["events"][-1]["created_at"] is not None
            invalid_skip = client.patch(url, headers=headers["tailor"], json={"stage": "sewing"})
            assert invalid_skip.status_code == 409
            customer_update = client.patch(url, headers=headers["customer"], json={"stage": "material_preparation"})
            assert customer_update.status_code == 403
            next_stage = client.patch(url, headers=headers["tailor"], json={"stage": "material_preparation"})
            assert next_stage.status_code == 200 and next_stage.json()["status"] == "processing"
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
