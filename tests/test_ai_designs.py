import base64
import io
import logging
import os
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ.setdefault("JWT_SECRET_KEY", "test-only-not-a-secret")

from fastapi import UploadFile
from fastapi import HTTPException
import httpx
from openai import APIStatusError
from PIL import Image
import pytest
from starlette.datastructures import Headers

from app.api.v1.endpoints import ai_designs
from app.core.config import settings
from app.models.engagement import AIDesign
from app.models.platform import AIGenerationBatch
from app.models.user import User
from app.models.wallet import Wallet
from app.main import app


class _BillingFakeSession:
    def __init__(self):
        self.rows = []
        self.wallet = SimpleNamespace(id=1, balance_kobo=100_000)
        self.committed = False

    def query(self, model):
        return _BillingFakeQuery(self, model)

    def add(self, row):
        self.rows.append(row)

    def flush(self):
        for row in self.rows:
            if isinstance(row, AIDesign) and row.id is None:
                row.id = sum(isinstance(item, AIDesign) for item in self.rows)
            if isinstance(row, AIGenerationBatch) and row.id is None:
                row.id = 1

    def commit(self):
        self.committed = True


class _BillingFakeQuery:
    def __init__(self, session, model):
        self.session, self.model = session, model

    def filter(self, *args):
        return self

    def with_for_update(self):
        return self

    def first(self):
        if self.model is User:
            return SimpleNamespace(id=23, is_active=True)
        if self.model is Wallet:
            return self.session.wallet
        return None

    def count(self):
        return sum(isinstance(row, AIDesign) for row in self.session.rows)


def test_fabric_reference_generation_saves_image(monkeypatch, tmp_path):
    fabric = io.BytesIO()
    Image.new("RGB", (8, 8), color="navy").save(fabric, format="PNG")
    style_reference = io.BytesIO()
    Image.new("RGB", (8, 8), color="red").save(style_reference, format="PNG")
    output = io.BytesIO()
    Image.new("RGB", (16, 16), color="gold").save(output, format="PNG")
    encoded_output = base64.b64encode(output.getvalue()).decode("ascii")
    calls = {}

    class FakeSession:
        def __init__(self):
            self.rows = []
            self.committed = False
            self.wallet = SimpleNamespace(id=1, balance_kobo=100_000)

        def query(self, model):
            return FakeQuery(self, model)

        def add(self, row):
            self.rows.append(row)

        def flush(self):
            for row in self.rows:
                if isinstance(row, AIDesign) and row.id is None:
                    row.id = sum(isinstance(item, AIDesign) for item in self.rows)
                if isinstance(row, AIGenerationBatch) and row.id is None:
                    row.id = 1

        def commit(self):
            self.committed = True

    class FakeQuery:
        def __init__(self, session, model):
            self.session, self.model = session, model

        def filter(self, *args):
            return self

        def with_for_update(self):
            return self

        def first(self):
            if self.model is User:
                return SimpleNamespace(id=23, is_active=True)
            if self.model is Wallet:
                return self.session.wallet
            return None

        def count(self):
            return sum(isinstance(row, AIDesign) for row in self.session.rows)

    class FakeImages:
        def edit(self, **kwargs):
            calls.update(kwargs)
            return SimpleNamespace(data=[SimpleNamespace(b64_json=encoded_output)])

    class FakeOpenAI:
        def __init__(self, *, api_key):
            calls["api_key"] = api_key
            self.images = FakeImages()

    monkeypatch.setattr(ai_designs, "OpenAI", FakeOpenAI)
    monkeypatch.setattr(ai_designs.settings, "OPENAI_API_KEY", "unit-test-key")
    monkeypatch.setattr(ai_designs.settings, "AI_DESIGN_STORAGE_DIR", tmp_path)

    upload = UploadFile(
        filename="fabric.png",
        file=io.BytesIO(fabric.getvalue()),
        headers=Headers({"content-type": "image/png"}),
    )
    db = FakeSession()
    result = ai_designs.generate_fabric_designs(
        request=SimpleNamespace(base_url="https://api.example/"),
        fabric_image=upload,
        style_reference_image=UploadFile(
            filename="outfit.png",
            file=io.BytesIO(style_reference.getvalue()),
            headers=Headers({"content-type": "image/png"}),
        ),
        style="agbada",
        occasion="wedding",
        notes=None,
        count=1,
        idempotency_key="test-generation-key-1",
        current_user=SimpleNamespace(id=23),
        db=db,
    )

    assert calls["api_key"] == "unit-test-key"
    assert calls["model"] == ai_designs.settings.OPENAI_IMAGE_MODEL
    assert [part[0] for part in calls["image"]] == ["fabric.png", "outfit-style-reference.png"]
    assert all(part[2] == "image/png" for part in calls["image"])
    assert "first uploaded image is the customer's FABRIC" in calls["prompt"]
    assert "second uploaded image is the OUTFIT STYLE reference" in calls["prompt"]
    assert len(result.designs) == 1
    assert result.designs[0].id == 1
    assert db.committed
    design = next(row for row in db.rows if isinstance(row, AIDesign))
    assert design.user_id == 23 and design.is_saved is False
    assert design.fabric_image_url.endswith("/fabric-" + design.fabric_image_url.split("fabric-")[-1])
    assert design.style_reference_image_url and "/style-reference-" in design.style_reference_image_url
    assert result.designs[0].fabric_image_url == design.fabric_image_url
    assert result.designs[0].style_reference_image_url == design.style_reference_image_url
    saved_path = tmp_path / "23" / result.designs[0].url.rsplit("/", 1)[-1]
    assert saved_path.is_file()
    with Image.open(saved_path) as saved_image:
        assert saved_image.size == (16, 16)


def test_single_image_prompt_remains_supported():
    prompt = ai_designs._fashion_prompt("agbada", "wedding", None)
    assert "uploaded fabric photograph" in prompt
    assert "second uploaded image" not in prompt


def test_unconfigured_openai_key_returns_clear_503(monkeypatch):
    monkeypatch.setattr(ai_designs.settings, "OPENAI_API_KEY", None)
    upload = UploadFile(
        filename="fabric.png",
        file=io.BytesIO(b"unread because configuration is checked first"),
        headers=Headers({"content-type": "image/png"}),
    )

    with pytest.raises(HTTPException) as error:
        ai_designs.generate_fabric_designs(
            request=SimpleNamespace(base_url="https://api.example/"),
            fabric_image=upload,
            style="agbada",
            occasion="wedding",
            notes=None,
            count=1,
            idempotency_key="test-generation-key-2",
            current_user=SimpleNamespace(id=23),
            db=_BillingFakeSession(),
        )

    assert error.value.status_code == 503
    assert "OPENAI_API_KEY" in error.value.detail


def test_http_generation_returns_503_before_calling_provider_without_key(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    operation = app.openapi()["paths"]["/api/v1/ai-designs/generate"]["post"]
    assert any(parameter.get("name") == "Idempotency-Key" for parameter in operation.get("parameters", []))
    form_schema = operation["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"].rsplit("/", 1)[-1]
    form_properties = app.openapi()["components"]["schemas"][form_schema]["properties"]
    assert "fabric_image" in form_properties
    assert "style_reference_image" in form_properties
    fabric = io.BytesIO()
    Image.new("RGB", (8, 8), color="navy").save(fabric, format="PNG")
    upload = UploadFile(filename="fabric.png", file=io.BytesIO(fabric.getvalue()), headers=Headers({"content-type": "image/png"}))
    with pytest.raises(HTTPException) as error:
        ai_designs.generate_fabric_designs(
            request=SimpleNamespace(base_url="https://api.example/"),
            fabric_image=upload,
            style="agbada",
            occasion="wedding",
            notes=None,
            count=1,
            idempotency_key="test-generation-key-3",
            current_user=SimpleNamespace(id=23),
            db=_BillingFakeSession(),
        )
    assert error.value.status_code == 503
    assert "OPENAI_API_KEY" in error.value.detail


def test_provider_quota_error_is_safe_and_maps_to_503(monkeypatch, tmp_path, caplog):
    fabric = io.BytesIO()
    Image.new("RGB", (8, 8), color="navy").save(fabric, format="PNG")
    provider_response = httpx.Response(
        429,
        request=httpx.Request("POST", "https://api.openai.com/v1/images/edits"),
        headers={"x-request-id": "req-test-safe"},
    )
    provider_error = APIStatusError(
        "provider response must not be copied into logs",
        response=provider_response,
        body={"code": "insufficient_quota", "type": "rate_limit_error"},
    )

    class FakeImages:
        def edit(self, **kwargs):
            raise provider_error

    class FakeOpenAI:
        def __init__(self, *, api_key):
            self.images = FakeImages()

    monkeypatch.setattr(ai_designs, "OpenAI", FakeOpenAI)
    monkeypatch.setattr(ai_designs.settings, "OPENAI_API_KEY", "unit-test-key")
    monkeypatch.setattr(ai_designs.settings, "AI_DESIGN_STORAGE_DIR", tmp_path)
    upload = UploadFile(
        filename="fabric.png",
        file=io.BytesIO(fabric.getvalue()),
        headers=Headers({"content-type": "image/png"}),
    )

    with caplog.at_level(logging.WARNING, logger=ai_designs.__name__):
        with pytest.raises(HTTPException) as error:
            ai_designs.generate_fabric_designs(
                request=SimpleNamespace(base_url="https://api.example/"),
                fabric_image=upload,
                style="agbada",
                occasion="wedding",
                notes=None,
                count=1,
                current_user=SimpleNamespace(id=23),
                idempotency_key="test-generation-key-4",
                db=_BillingFakeSession(),
            )

    assert error.value.status_code == 503
    assert "status=429" in caplog.text
    assert "insufficient_quota" in caplog.text
    assert "req-test-safe" in caplog.text
    assert "unit-test-key" not in caplog.text
    assert "provider response must not be copied into logs" not in caplog.text
