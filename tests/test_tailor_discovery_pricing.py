from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.tailor import Tailor
from app.models.tailoring_pricing import TailoringPriceRule
from app.models.user import User


def _test_context():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    def override_db():
        db = factory()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db] = override_db
    db = factory()
    customer = User(phone_number="+2348000099001", password_hash="x", is_active=True)
    nearby_user = User(phone_number="+2348000099002", password_hash="x", is_active=True)
    far_user = User(phone_number="+2348000099003", password_hash="x", is_active=True)
    pending_user = User(phone_number="+2348000099004", password_hash="x", is_active=True)
    admin = User(phone_number="+2348000099005", password_hash="x", is_active=True, is_admin=True)
    db.add_all([customer, nearby_user, far_user, pending_user, admin]); db.flush()
    db.add_all([
        Tailor(user_id=nearby_user.id, business_name="Nearby Needle", state="Lagos", lga="Ikeja", address="Private home address", specialization="Ankara", is_active=True, approval_status="approved", business_latitude=6.6018, business_longitude=3.3515),
        Tailor(user_id=far_user.id, business_name="Far Needle", state="Abuja", lga="Garki", is_active=True, approval_status="approved", business_latitude=9.0765, business_longitude=7.3986),
        Tailor(user_id=pending_user.id, business_name="Pending Tailor", is_active=False, approval_status="pending", business_latitude=6.6020, business_longitude=3.3520),
        TailoringPriceRule(state="Lagos", garment_type="agbada", material_type="ankara", complexity="medium", labor_min_kobo=50_000, labor_max_kobo=80_000, active=True, updated_by=admin.id),
    ])
    db.commit()
    tokens = {"customer": create_access_token(customer.id), "admin": create_access_token(admin.id), "tailor": create_access_token(nearby_user.id)}
    db.close()
    return engine, tokens


def test_nearby_directory_filters_approved_distance_and_hides_private_address():
    engine, tokens = _test_context()
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/tailors?latitude=6.6&longitude=3.35&radius_km=10", headers={"Authorization": f"Bearer {tokens['customer']}"})
            assert response.status_code == 200, response.text
            rows = response.json()
            assert [r["business_name"] for r in rows] == ["Nearby Needle"]
            assert rows[0]["distance_km"] < 1
            assert "address" not in rows[0]
            assert client.get("/api/v1/tailors?latitude=6.6").status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine); engine.dispose()


def test_price_estimate_requires_admin_rule_and_is_labeled_estimate():
    engine, tokens = _test_context()
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {tokens['customer']}"}
            response = client.post("/api/v1/tailoring-pricing/estimate", headers=headers, json={
                "state": "Lagos", "garment_type": "Agbada", "material_type": "Ankara", "complexity": "Medium", "quantity": 1,
            })
            assert response.status_code == 200, response.text
            assert response.json()["estimate_only"] is True
            assert response.json()["total_min_kobo"] == 50_000
            unavailable = client.post("/api/v1/tailoring-pricing/estimate", headers=headers, json={
                "state": "Kano", "garment_type": "Kaftan", "material_type": "Cotton", "complexity": "Simple",
            })
            assert unavailable.status_code == 404
            unauthorized = client.get("/api/v1/tailoring-pricing/admin/price-rules", headers=headers)
            assert unauthorized.status_code == 403
            assert client.get("/api/v1/tailoring-pricing/admin/price-rules", headers={"Authorization": f"Bearer {tokens['admin']}"}).status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine); engine.dispose()
