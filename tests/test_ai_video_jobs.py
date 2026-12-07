from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.engagement import AIDesign, AIGarmentVideoJob
from app.models.user import User


def test_video_job_is_recorded_as_disabled_without_calling_provider():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    def override_db():
        db = factory()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db] = override_db
    db = factory()
    owner = User(phone_number="+2348000077001", password_hash="x", is_active=True)
    other = User(phone_number="+2348000077002", password_hash="x", is_active=True)
    db.add_all([owner, other]); db.flush()
    design = AIDesign(user_id=owner.id, image_url="/media/design.png", style="Agbada", occasion="Wedding", model="test")
    db.add(design); db.commit()
    design_id, owner_id, other_id = design.id, owner.id, other.id
    db.close()
    try:
        with TestClient(app) as client:
            status = client.get("/api/v1/ai-designs/video/status")
            assert status.status_code == 200 and status.json()["enabled"] is False
            owner_auth = {"Authorization": f"Bearer {create_access_token(owner_id)}"}
            other_auth = {"Authorization": f"Bearer {create_access_token(other_id)}"}
            started = client.post("/api/v1/ai-designs/video/jobs", headers=owner_auth, json={"design_id": design_id})
            assert started.status_code == 202, started.text
            assert started.json()["status"] == "disabled"
            assert started.json()["video_url"] is None
            job_id = started.json()["id"]
            assert client.get(f"/api/v1/ai-designs/video/jobs/{job_id}", headers=other_auth).status_code == 404
            assert client.get(f"/api/v1/ai-designs/video/jobs/{job_id}", headers=owner_auth).json()["failure_code"] == "provider_unavailable"
        db = factory()
        try: assert db.query(AIGarmentVideoJob).count() == 1
        finally: db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine); engine.dispose()
