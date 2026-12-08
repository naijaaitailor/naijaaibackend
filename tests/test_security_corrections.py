import hashlib
import hmac
import time

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core import rate_limit
from app.api.v1.endpoints.ai_designs import (
    _design_out,
    _private_design_file,
    _private_design_path,
    _private_media_url,
    _share_signature,
    read_private_design_media,
)
from app.core.database import Base
from app.models.engagement import AIDesign
from app.models.user import User
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


def _production_settings(**overrides):
    values = {
        "DATABASE_URL": "postgresql://example.invalid/db",
        "JWT_SECRET_KEY": "a" * 48,
        "DEBUG": False,
        "OTP_TEST_MODE": False,
        "OTP_DEMO_REGISTRATION_MODE": False,
        "BANK_ACCOUNT_ENCRYPTION_KEY": "b" * 48,
        "RATE_LIMIT_REDIS_URL": "redis://redis.test:6379/0",
        "CORS_ORIGINS": "https://tailor.example.com,https://www.example.com",
        "FRONTEND_BASE_URL": "https://tailor.example.com",
        "PAYSTACK_SECRET_KEY": "sk_test_example",
        "PAYSTACK_PUBLIC_KEY": "pk_test_example",
        "PAYSTACK_WEBHOOK_SECRETS": "whk_test_id=whsec_example",
    }
    values.update(overrides)
    return Settings(**values)


def test_production_configuration_requires_safe_security_settings():
    with pytest.raises(ValidationError, match="BANK_ACCOUNT_ENCRYPTION_KEY"):
        _production_settings(BANK_ACCOUNT_ENCRYPTION_KEY=None)
    with pytest.raises(ValidationError, match="RATE_LIMIT_REDIS_URL"):
        _production_settings(RATE_LIMIT_REDIS_URL=None)
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        _production_settings(CORS_ORIGINS="*")
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        _production_settings(JWT_SECRET_KEY="short")
    with pytest.raises(ValidationError, match="DEBUG=false"):
        _production_settings(ENVIRONMENT="production", DEBUG=True)


def test_production_rejects_test_keys_when_live_payments_are_enabled():
    with pytest.raises(ValidationError, match="live secret key"):
        _production_settings(PAYSTACK_LIVE_PAYMENTS_ENABLED=True)
    configured = _production_settings(
        PAYSTACK_LIVE_PAYMENTS_ENABLED=True,
        PAYSTACK_SECRET_KEY="sk_live_" + "x" * 32,
        PAYSTACK_PUBLIC_KEY="pk_live_" + "x" * 32,
        PAYSTACK_WEBHOOK_SECRETS="whk_live_id=whsec_" + "x" * 32,
    )
    assert configured.PAYSTACK_LIVE_PAYMENTS_ENABLED is True


def test_rate_limiter_development_fallback_limits_without_storing_identity(monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_REDIS_URL", None)
    monkeypatch.setattr(settings, "REDIS_URL", None)
    rate_limit._memory_counters.clear()
    identity = "+2348000000000"
    assert rate_limit.consume_rate_limit("test", identity, limit=1, window_seconds=60)[0]
    assert not rate_limit.consume_rate_limit("test", identity, limit=1, window_seconds=60)[0]
    assert identity not in " ".join(rate_limit._memory_counters)


def test_production_rate_limiter_fails_closed_without_shared_redis(monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_REDIS_URL", None)
    monkeypatch.setattr(settings, "REDIS_URL", None)
    with pytest.raises(rate_limit.RateLimitUnavailable):
        rate_limit.consume_rate_limit("login", "phone", limit=1, window_seconds=60)


def test_sensitive_routes_have_configured_rate_limit_buckets():
    assert rate_limit._rule("POST", "/api/v1/auth/login")[0] == "auth-ip"
    assert rate_limit._rule("POST", "/api/v1/ai-designs/generate")[0] == "ai-generation"
    assert rate_limit._rule("GET", "/api/v1/ai-designs/shared/1/x.png")[0] == "design-share"
    assert rate_limit._rule("POST", "/api/v1/provider-finance/settlements")[0] == "financial"
    assert rate_limit._rule("POST", "/api/v1/wallets/webhook")[0] == "paystack-webhook-ip"


def test_private_media_resolves_only_referenced_files_and_migrates_legacy_urls(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AI_DESIGN_STORAGE_DIR", tmp_path / "private-ai")
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_STORAGE_DIR", tmp_path / "media")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            user = User(phone_number="+2348000000991", password_hash="unused")
            db.add(user)
            db.flush()
            filename = "image-123.png"
            legacy = AIDesign(user_id=user.id, image_url=f"https://old.example/media/ai-designs/{user.id}/{filename}",
                              style="Agbada", occasion="Wedding", model="test")
            db.add(legacy)
            db.commit()
            media = tmp_path / "media" / "ai-designs" / str(user.id)
            media.mkdir(parents=True)
            path = media / filename
            path.write_bytes(b"image")
            assert _private_media_url(legacy.image_url, user.id) == f"/api/v1/ai-designs/private-media/{user.id}/{filename}"
            assert _design_out(legacy).image_url == f"/api/v1/ai-designs/private-media/{user.id}/{filename}"
            assert _private_design_file(user.id, filename, db) == path.resolve()
            authorized_response = read_private_design_media(
                user.id, filename, db, user
            )
            assert authorized_response.path == path.resolve()
            assert _share_signature(legacy.id, user.id, filename, 1) != _share_signature(legacy.id, user.id, filename, 2)
            with pytest.raises(HTTPException) as exc:
                _private_design_file(user.id, "not-referenced.png", db)
            assert exc.value.status_code == 404
            private_filename = "private-456.png"
            private_row = AIDesign(
                user_id=user.id,
                image_url=f"/api/v1/ai-designs/private-media/{user.id}/{private_filename}",
                style="Agbada", occasion="Wedding", model="test",
            )
            db.add(private_row)
            db.commit()
            private_folder = tmp_path / "private-ai" / str(user.id)
            private_folder.mkdir(parents=True)
            private_path = private_folder / private_filename
            private_path.write_bytes(b"new image")
            assert _private_design_file(user.id, private_filename, db) == private_path.resolve()
            with pytest.raises(HTTPException) as unauthorized:
                read_private_design_media(user.id, private_filename, db, type("UserRef", (), {"id": user.id + 1})())
            assert unauthorized.value.status_code == 404
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_private_design_responses_normalize_proxy_and_outdated_absolute_hosts():
    owner_id = 734
    filename = "existing-design.png"
    canonical = f"/api/v1/ai-designs/private-media/{owner_id}/{filename}"

    # Railway/proxy request.base_url can reflect an internal or stale host.
    # Responses must remain relative so Flutter resolves them against its
    # configured HTTPS production origin while keeping private-media auth.
    for supplied in (
        f"http://naijaaibackend.railway.internal/api/v1/ai-designs/private-media/99/{filename}",
        f"https://old-api.example.test/api/v1/ai-designs/private-media/99/{filename}?signature=do-not-return",
        f"https://old-api.example.test/media/ai-designs/99/{filename}",
    ):
        assert _private_media_url(supplied, owner_id) == canonical

    assert _private_design_path(owner_id, filename) == canonical


def test_public_media_does_not_serve_legacy_private_design_paths():
    from app.main import public_media

    with pytest.raises(HTTPException) as exc:
        public_media("ai-designs/44/private.png")
    assert exc.value.status_code == 404


def test_design_share_signature_is_bound_to_design_owner_file_and_expiry(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "private-test-key")
    expires = int(time.time()) + 300
    signed = _share_signature(1, 2, "x.png", expires)
    message = f"1:2:x.png:{expires}".encode()
    key = hashlib.sha256(b"naija-ai-design-share-v1:private-test-key").digest()
    assert hmac.compare_digest(signed, hmac.new(key, message, hashlib.sha256).hexdigest())
    assert signed != _share_signature(1, 3, "x.png", expires)


def test_share_capability_is_redacted_from_uvicorn_access_logs():
    import logging
    from app.core.logging import _ShareCapabilityRedactionFilter

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 1, "%s %s %s", (
        "client", "GET", "/api/v1/ai-designs/shared/1/x.png?expires=123&signature=sensitive",
    ), None)
    assert _ShareCapabilityRedactionFilter().filter(record)
    assert "sensitive" not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()


def test_generated_video_payload_never_returns_provider_bearer_url(monkeypatch):
    from types import SimpleNamespace
    from app.services.ai_video_service import video_job_payload, _store_provider_video

    monkeypatch.setattr(settings, "AI_VIDEO_ENABLED", False)
    row = SimpleNamespace(
        id=5, job_reference="test-job", design_id=2, status="succeeded", progress=100,
        provider="runway", result_video_url="https://cdn.provider.test/private-token.mp4",
        failure_code=None, failure_message=None, created_at=None, user_id=4,
    )
    payload = video_job_payload(row)
    assert payload["video_url"] is None
    assert "private-token" not in str(payload)
    assert _store_provider_video(row, "https://127.0.0.1/internal.mp4") is None
