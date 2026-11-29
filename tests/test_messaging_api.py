from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.user import User
from app.models.wallet import Wallet


def test_conversation_auth_persistence_receipts_and_private_attachments(tmp_path, monkeypatch):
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
    monkeypatch.setattr("app.api.v1.endpoints.messaging.SessionLocal", session_factory)
    monkeypatch.setattr("app.api.v1.endpoints.messaging.settings.PRIVATE_MESSAGE_STORAGE_DIR", tmp_path / "private-files")
    db = session_factory()
    users = {}
    for key, phone, admin in (("customer", "+2348000000201", False), ("other", "+2348000000202", False), ("admin", "+2348000000203", True)):
        user = User(phone_number=phone, password_hash=hash_password("fixture-password"), is_phone_verified=True, is_admin=admin)
        db.add(user)
        db.flush()
        db.add(Wallet(user_id=user.id, wallet_number=f"82{user.id:011d}", currency="NGN", balance_kobo=0))
        users[key] = user.id
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            tokens = {}
            for key, phone in (("customer", "+2348000000201"), ("other", "+2348000000202"), ("admin", "+2348000000203")):
                tokens[key] = {"Authorization": f"Bearer {create_access_token(users[key])}"}

            created = client.post("/api/v1/messaging/conversations", headers=tokens["customer"], json={"conversation_type": "support", "subject": "Order help"})
            assert created.status_code == 201, created.text
            conversation_id = created.json()["id"]
            assert client.get(f"/api/v1/messaging/conversations/{conversation_id}/messages", headers=tokens["other"]).status_code == 403

            sent = client.post(f"/api/v1/messaging/conversations/{conversation_id}/messages", headers=tokens["customer"], json={"body": "Please help with my order."})
            assert sent.status_code == 201, sent.text
            message_id = sent.json()["id"]
            admin_inbox = client.get("/api/v1/messaging/conversations", headers=tokens["admin"])
            assert admin_inbox.status_code == 200 and admin_inbox.json()[0]["unread_count"] == 1
            admin_notifications = client.get("/api/v1/messaging/notifications?unread_only=true", headers=tokens["admin"])
            assert admin_notifications.status_code == 200 and admin_notifications.json()[0]["message_id"] == message_id

            reply = client.post(f"/api/v1/messaging/conversations/{conversation_id}/messages", headers=tokens["admin"], json={"body": "We can help."})
            assert reply.status_code == 201, reply.text
            history = client.get(f"/api/v1/messaging/conversations/{conversation_id}/messages", headers=tokens["customer"])
            assert [row["body"] for row in history.json()] == ["Please help with my order.", "We can help."]
            marked = client.post(f"/api/v1/messaging/conversations/{conversation_id}/read", headers=tokens["customer"])
            assert marked.status_code == 200 and marked.json()["marked_read"] == 1

            upload = client.post(f"/api/v1/messaging/conversations/{conversation_id}/attachments", headers=tokens["customer"], files={"file": ("look.png", b"\x89PNG\r\n\x1a\nprivate-image", "image/png")})
            assert upload.status_code == 201, upload.text
            attachment_id = upload.json()["id"]
            attached = client.post(f"/api/v1/messaging/conversations/{conversation_id}/messages", headers=tokens["customer"], json={"attachment_id": attachment_id})
            assert attached.status_code == 201 and attached.json()["attachment"]["id"] == attachment_id
            assert client.get(f"/api/v1/messaging/attachments/{attachment_id}", headers=tokens["other"]).status_code == 403
            assert client.get(f"/api/v1/messaging/attachments/{attachment_id}", headers=tokens["customer"]).content.endswith(b"private-image")

            ticket = client.post("/api/v1/messaging/ws-ticket", headers=tokens["customer"]).json()["ticket"]
            with client.websocket_connect("/api/v1/messaging/ws") as ws:
                ws.send_json({"type": "auth", "ticket": ticket})
                assert ws.receive_json()["type"] == "connected"
                ws.send_json({"type": "ping"})
                assert ws.receive_json()["type"] == "pong"
            with client.websocket_connect("/api/v1/messaging/ws") as ws:
                ws.send_json({"type": "auth", "ticket": ticket})
                from starlette.websockets import WebSocketDisconnect
                try:
                    ws.receive_json()
                    assert False, "a one-use ticket must not authenticate twice"
                except WebSocketDisconnect as exc:
                    assert exc.code == 4401
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
