from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.user import User


def test_tailor_application_validation_status_and_admin_approval():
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
    applicant = User(phone_number="+2348000000411", is_active=True)
    admin = User(phone_number="+2348000000412", is_active=True, is_admin=True)
    db.add_all([applicant, admin])
    db.commit()
    applicant_token = create_access_token(applicant.id)
    admin_token = create_access_token(admin.id)
    db.close()
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {applicant_token}"}
            incomplete = client.post("/api/v1/tailors/register", headers=headers, json={"business_name": "Needle House"})
            assert incomplete.status_code == 422
            created = client.post("/api/v1/tailors/register", headers=headers, json={
                "business_name": "Needle House", "state": "Lagos", "lga": "Ikeja", "bio": "Custom clothing",
                "address": "Private street 12"
            })
            assert created.status_code == 201, created.text
            assert created.json()["is_active"] is False
            pending = client.get("/api/v1/tailors/me", headers=headers)
            assert pending.status_code == 200 and pending.json()["id"] == created.json()["id"]
            duplicate = client.post("/api/v1/tailors/register", headers=headers, json={
                "business_name": "Needle House 2", "state": "Lagos", "lga": "Ikeja"
            })
            assert duplicate.status_code == 409
            assert client.get("/api/v1/tailors").json() == []
            approved = client.patch(
                f"/api/v1/tailors/{created.json()['id']}/approval?is_active=true",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert approved.status_code == 200 and approved.json()["is_active"] is True
            public_list = client.get("/api/v1/tailors?q=needle")
            assert len(public_list.json()) == 1
            assert "address" not in public_list.json()[0]
            assert public_list.json()[0]["business_name"] == "Needle House"
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
