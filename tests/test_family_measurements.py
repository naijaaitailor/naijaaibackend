from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.user import User
from app.models.tailor import Tailor
from app.core.config import settings


def test_family_members_and_measurement_history_are_private_and_typed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FAMILY_MEMBER_STORAGE_DIR", tmp_path / "family-photos")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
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
    owner = User(phone_number="+2348000000611", is_active=True)
    other = User(phone_number="+2348000000612", is_active=True)
    db.add_all([owner, other])
    db.commit()
    tailor = Tailor(
        user_id=other.id,
        business_name="Mimi Tailors",
        is_active=True,
        approval_status="approved",
    )
    db.add(tailor)
    db.commit()
    tailor_id = tailor.id
    owner_token = create_access_token(owner.id)
    other_token = create_access_token(other.id)
    db.close()

    try:
        with TestClient(app) as client:
            owner_headers = {"Authorization": f"Bearer {owner_token}"}
            other_headers = {"Authorization": f"Bearer {other_token}"}
            created = client.post(
                "/api/v1/family-members",
                headers=owner_headers,
                json={
                    "name": "Mimi",
                    "gender": "female",
                    "age_group": "child",
                    "preferences": {"style": "modest"},
                },
            )
            assert created.status_code == 201, created.text
            member_id = created.json()["id"]
            photo = client.post(
                f"/api/v1/family-members/{member_id}/photo",
                headers=owner_headers,
                files={"file": ("portrait.png", b"\x89PNG\r\n\x1a\nprivate-image", "image/png")},
            )
            assert photo.status_code == 200, photo.text
            assert photo.json()["profile_photo_url"] == f"/family-members/{member_id}/photo"
            private_photo = client.get(
                f"/api/v1/family-members/{member_id}/photo", headers=owner_headers
            )
            assert private_photo.status_code == 200
            assert private_photo.content == b"\x89PNG\r\n\x1a\nprivate-image"
            assert private_photo.headers["cache-control"] == "private, no-store"
            assert client.get(
                f"/api/v1/family-members/{member_id}/photo", headers=other_headers
            ).status_code == 404
            invalid_photo = client.post(
                f"/api/v1/family-members/{member_id}/photo",
                headers=owner_headers,
                files={"file": ("portrait.png", b"not png", "image/png")},
            )
            assert invalid_photo.status_code == 415
            assert client.get(
                f"/api/v1/family-members/{member_id}", headers=other_headers
            ).status_code == 404

            measurement = client.post(
                "/api/v1/measurements",
                headers=owner_headers,
                json={
                    "name": "Mimi school outfit",
                    "family_member_id": member_id,
                    "gender": "female",
                    "unit": "in",
                    "bust": 25.5,
                    "dress_length": 34,
                    "extra_measurements": {"preferred_sleeve": 12},
                },
            )
            assert measurement.status_code == 201, measurement.text
            measurement_id = measurement.json()["id"]
            assert measurement.json()["unit"] == "in"
            assert measurement.json()["bust"] == 25.5
            assert measurement.json()["extra_measurements"]["preferred_sleeve"] == 12
            renamed = client.patch(
                f"/api/v1/family-members/{member_id}",
                headers=owner_headers,
                json={"name": "Mimi B."},
            )
            assert renamed.status_code == 200
            assert client.patch(
                f"/api/v1/family-members/{member_id}",
                headers=owner_headers,
                json={"gender": "male"},
            ).status_code == 409

            second = client.post(
                "/api/v1/measurements",
                headers=owner_headers,
                json={"name": "Mimi updated measurements", "family_member_id": member_id, "unit": "cm"},
            )
            assert second.status_code == 201
            history = client.get(
                f"/api/v1/measurements?family_member_id={member_id}",
                headers=owner_headers,
            )
            assert history.status_code == 200 and len(history.json()) == 2
            assert client.get(
                f"/api/v1/measurements/{measurement_id}", headers=other_headers
            ).status_code == 404

            cross_owner = client.post(
                "/api/v1/measurements",
                headers=other_headers,
                json={"name": "Not yours", "family_member_id": member_id},
            )
            assert cross_owner.status_code == 404

            archived = client.post(
                f"/api/v1/family-members/{member_id}/archive",
                headers=owner_headers,
            )
            assert archived.status_code == 200
            assert archived.json()["archived_at"] is not None
            assert client.get(
                "/api/v1/family-members", headers=owner_headers
            ).json() == []
            assert len(client.get(
                "/api/v1/family-members?archived=true", headers=owner_headers
            ).json()) == 1
            assert len(client.get(
                f"/api/v1/measurements?family_member_id={member_id}",
                headers=owner_headers,
            ).json()) == 2
            assert client.post(
                "/api/v1/measurements",
                headers=owner_headers,
                json={
                    "name": "Archived profile should not accept edits",
                    "family_member_id": member_id,
                },
            ).status_code == 409
            assert client.post(
                "/api/v1/tailoring-requests",
                headers=owner_headers,
                json={
                    "tailor_id": tailor_id,
                    "measurement_id": measurement_id,
                    "delivery_address": "12 Test Street, Ikeja",
                },
            ).status_code == 409
            restored = client.post(
                f"/api/v1/family-members/{member_id}/restore",
                headers=owner_headers,
            )
            assert restored.status_code == 200
            assert restored.json()["archived_at"] is None

            tailoring_request = client.post(
                "/api/v1/tailoring-requests",
                headers=owner_headers,
                json={
                    "tailor_id": tailor_id,
                    "measurement_id": measurement_id,
                    "delivery_address": "12 Test Street, Ikeja",
                    "instructions": "Use the saved family measurement profile.",
                },
            )
            assert tailoring_request.status_code == 201, tailoring_request.text
            assert tailoring_request.json()["measurement_id"] == measurement_id
            assert tailoring_request.json()["measurement_profile"]["name"] == "Mimi school outfit"
            assert tailoring_request.json()["measurement_profile"]["values"]["bust"] == 25.5
            request_id = tailoring_request.json()["id"]

            tailor_requests = client.get(
                "/api/v1/tailoring-requests", headers=other_headers
            )
            assert tailor_requests.status_code == 200
            assert tailor_requests.json()[0]["measurement_profile"]["unit"] == "in"
            tailor_detail = client.get(
                f"/api/v1/tailoring-requests/{request_id}", headers=other_headers
            )
            assert tailor_detail.status_code == 200, tailor_detail.text
            assert tailor_detail.json()["measurement_profile"]["values"]["bust"] == 25.5

            other_users_measurement_request = client.post(
                "/api/v1/tailoring-requests",
                headers=other_headers,
                json={
                    "tailor_id": tailor_id,
                    "measurement_id": measurement_id,
                    "delivery_address": "12 Test Street, Ikeja",
                },
            )
            assert other_users_measurement_request.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
