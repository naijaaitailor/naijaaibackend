import base64
import binascii
import hashlib
import io
import json
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from openai import APIConnectionError, APIStatusError, OpenAI
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.engagement import AIDesign
from app.models.user import User
from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction
from app.models.platform import AIGenerationBatch
from app.schemas.engagement import AIDesignOut, AIDesignUpdate
from app.services.platform_service import get_platform_config

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_SIDE = 12_000


class GeneratedDesign(BaseModel):
    id: int | None = None
    url: str
    fabric_image_url: str | None = None
    style_reference_image_url: str | None = None


class DesignGenerationResponse(BaseModel):
    model: str
    designs: list[GeneratedDesign]


def _fashion_prompt(style: str, occasion: str, notes: str | None, has_style_reference: bool = False) -> str:
    details = [f"Garment style: {style}.", f"Occasion: {occasion}."]
    if notes:
        details.append(f"Additional customer preferences: {notes.strip()}.")
    reference_instructions = (
        " The first uploaded image is the customer's FABRIC: preserve its colours, print, weave and texture. "
        "The second uploaded image is the OUTFIT STYLE reference: use it only for garment silhouette, cut, "
        "construction and styling. Never copy the second image's fabric, print, colour or texture. Combine "
        "the style of image two with the textile shown in image one."
        if has_style_reference else
        " Use the uploaded fabric photograph as the textile reference and preserve its colours, print, weave and texture."
    )
    return (
        "Create a polished, photorealistic Nigerian fashion design using the "
        + reference_instructions + " Do not substitute a different fabric. Show a complete, "
        "wearable garment on one adult model in a neutral studio setting. "
        "Avoid text, watermarks, collages and unrelated props. " + " ".join(details)
    )


@router.post("/generate", response_model=DesignGenerationResponse)
def generate_fabric_designs(
    request: Request,
    fabric_image: UploadFile = File(...),
    style_reference_image: UploadFile | None = File(default=None),
    style: str = Form(min_length=2, max_length=100),
    occasion: str = Form(default="Everyday", min_length=2, max_length=100),
    notes: str | None = Form(default=None, max_length=500),
    count: int = Form(default=1, ge=1, le=4),
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DesignGenerationResponse:
    """Create outfit concepts grounded in a customer's uploaded fabric."""
    user_id = current_user.id
    if not settings.OPENAI_API_KEY or not settings.OPENAI_API_KEY.strip():
        logger.warning("AI image generation is unavailable: OPENAI_API_KEY is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI image generation is not configured. Set OPENAI_API_KEY on the backend.",
        )

    def normalize_upload(upload: UploadFile, label: str) -> bytes:
        if upload.content_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise HTTPException(status_code=415, detail=f"Upload a JPEG, PNG, or WebP {label} image.")
        raw = upload.file.read(settings.AI_DESIGN_MAX_UPLOAD_BYTES + 1)
        if not raw or len(raw) > settings.AI_DESIGN_MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"The {label} image is empty or exceeds the upload limit.")
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in ALLOWED_FORMATS:
                    raise HTTPException(status_code=415, detail=f"Upload a JPEG, PNG, or WebP {label} image.")
                if image.width > MAX_IMAGE_SIDE or image.height > MAX_IMAGE_SIDE:
                    raise HTTPException(status_code=413, detail=f"The {label} image dimensions are too large.")
                image.load()
                normalized = io.BytesIO()
                image.convert("RGB").save(normalized, format="PNG")
                content = normalized.getvalue()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise HTTPException(status_code=400, detail=f"The uploaded {label} file is not a valid image.") from exc
        if len(content) > settings.AI_DESIGN_MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"The processed {label} image exceeds the upload limit.")
        return content

    image_bytes = normalize_upload(fabric_image, "fabric")
    # Direct service calls (including integrations that invoke this callable
    # without FastAPI dependency resolution) see the File marker as the default.
    style_upload = style_reference_image if isinstance(style_reference_image, UploadFile) else None
    style_image_bytes = normalize_upload(style_upload, "style reference") if style_upload else None

    request_hash = hashlib.sha256(json.dumps({
        "image": hashlib.sha256(image_bytes).hexdigest(),
        "style_reference_image": hashlib.sha256(style_image_bytes).hexdigest() if style_image_bytes else None,
        "style": style.strip(), "occasion": occasion.strip(),
        "notes": notes.strip() if notes else None, "count": count,
    }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    stored = db.query(AIGenerationBatch).filter(
        AIGenerationBatch.user_id == user_id,
        AIGenerationBatch.idempotency_key == idempotency_key.strip(),
    ).first()
    if stored:
        if stored.request_hash != request_hash:
            raise HTTPException(status_code=409, detail="This generation key was already used for different input.")
        if stored.status == "completed" and stored.result:
            return DesignGenerationResponse.model_validate(stored.result)
        raise HTTPException(status_code=409, detail="This generation request has already been processed or failed. Start a new request with a new key.")

    account = db.query(User).filter(User.id == user_id).with_for_update().first()
    if account is None or not account.is_active:
        raise HTTPException(status_code=401, detail="User account is unavailable.")
    # Recheck after the row lock to serialize quota usage and duplicate keys.
    stored = db.query(AIGenerationBatch).filter(
        AIGenerationBatch.user_id == user_id,
        AIGenerationBatch.idempotency_key == idempotency_key.strip(),
    ).first()
    if stored:
        db.rollback()
        if stored.request_hash != request_hash:
            raise HTTPException(status_code=409, detail="This generation key was already used for different input.")
        if stored.status == "completed" and stored.result:
            return DesignGenerationResponse.model_validate(stored.result)
        raise HTTPException(status_code=409, detail="This generation request has already been processed or failed. Start a new request with a new key.")

    config = get_platform_config(db)
    billing = config["ai_billing"]
    successful_count = db.query(AIDesign.id).filter(AIDesign.user_id == user_id).count()
    free_remaining = max(0, int(billing["free_quota"]) - successful_count)
    expected_paid = max(0, count - free_remaining)
    wallet = db.query(Wallet).filter(Wallet.user_id == user_id).with_for_update().first()
    if expected_paid and wallet is None:
        raise HTTPException(status_code=404, detail="Wallet not found for this account.")
    if expected_paid and wallet.balance_kobo < expected_paid * int(billing["price_kobo"]):
        raise HTTPException(status_code=402, detail="Insufficient wallet balance for this generation. Add funds or reduce the image count.")
    batch = AIGenerationBatch(user_id=user_id, idempotency_key=idempotency_key.strip(), request_hash=request_hash, status="processing")
    db.add(batch)
    db.flush()

    try:
        result = OpenAI(api_key=settings.OPENAI_API_KEY).images.edit(
            model=settings.OPENAI_IMAGE_MODEL,
            # The input is normalized to PNG above, so its filename and MIME
            # type must describe those bytes, regardless of the original file.
            image=[("fabric.png", image_bytes, "image/png"), ("outfit-style-reference.png", style_image_bytes, "image/png")]
            if style_image_bytes else ("fabric.png", image_bytes, "image/png"),
            prompt=_fashion_prompt(style, occasion, notes, style_image_bytes is not None),
            n=count,
            size="1024x1024",
        )
    except APIConnectionError as exc:
        logger.warning("OpenAI image request could not connect")
        batch.status = "failed"
        db.commit()
        raise HTTPException(status_code=502, detail="AI image service is temporarily unavailable.") from exc
    except APIStatusError as exc:
        logger.warning(
            "OpenAI image request failed: status=%s code=%s type=%s request_id=%s",
            exc.status_code,
            exc.code,
            exc.type,
            exc.request_id,
        )
        batch.status = "failed"
        db.commit()
        if exc.status_code == 429 or exc.status_code >= 500:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI image service is temporarily unavailable due to provider limits or an upstream outage.",
            ) from exc
        if exc.status_code in {401, 403, 404}:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI image provider rejected its credentials or model configuration.",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI image generation request was rejected by the provider.",
        ) from exc

    storage_dir = Path(settings.AI_DESIGN_STORAGE_DIR) / str(user_id)
    storage_dir.mkdir(parents=True, exist_ok=True)
    # Keep the two source inputs once per successful batch and reference them
    # from every generated result; failed provider requests leave no source files.
    def save_source(content: bytes, prefix: str) -> str:
        name = f"{prefix}-{uuid.uuid4().hex}.png"
        (storage_dir / name).write_bytes(content)
        return str(request.base_url).rstrip("/") + f"/media/ai-designs/{user_id}/{name}"

    fabric_image_url = save_source(image_bytes, "fabric")
    style_reference_image_url = save_source(style_image_bytes, "style-reference") if style_image_bytes else None
    urls: list[GeneratedDesign] = []
    for item in result.data or []:
        if not item.b64_json:
            continue
        try:
            image_bytes = base64.b64decode(item.b64_json, validate=True)
        except (binascii.Error, ValueError) as exc:
            logger.error("OpenAI returned an invalid image payload")
            raise HTTPException(status_code=502, detail="AI image generation returned invalid output.") from exc
        filename = f"{uuid.uuid4().hex}.png"
        (storage_dir / filename).write_bytes(image_bytes)
        image_url = str(request.base_url).rstrip("/") + f"/media/ai-designs/{user_id}/{filename}"
        row = AIDesign(
            user_id=user_id,
            image_url=image_url,
            fabric_image_url=fabric_image_url,
            style_reference_image_url=style_reference_image_url,
            style=style,
            occasion=occasion,
            notes=notes.strip() if notes else None,
            model=settings.OPENAI_IMAGE_MODEL,
            is_saved=False,
        )
        db.add(row)
        db.flush()
        urls.append(GeneratedDesign(id=row.id, url=image_url, fabric_image_url=fabric_image_url, style_reference_image_url=style_reference_image_url))

    if not urls:
        batch.status = "failed"
        db.commit()
        raise HTTPException(status_code=502, detail="AI image generation returned no images.")

    billed_images = max(0, len(urls) - free_remaining)
    charged_kobo = billed_images * int(billing["price_kobo"])
    if charged_kobo:
        # Wallet and generation rows commit together; retries with this key
        # replay the stored response and cannot debit the wallet twice.
        if wallet is None or wallet.balance_kobo < charged_kobo:
            batch.status = "failed"
            db.commit()
            raise HTTPException(status_code=402, detail="Insufficient wallet balance for the generated images.")
        wallet.balance_kobo -= charged_kobo
        transaction_ref = "NATAI_" + hashlib.sha256(f"{user_id}:{idempotency_key.strip()}".encode()).hexdigest()[:48]
        db.add(WalletTransaction(
            wallet_id=wallet.id, user_id=user_id, reference=transaction_ref,
            transaction_type="ai_generation", status="success", amount_kobo=charged_kobo,
            description=f"AI fashion generation ({billed_images} image{'s' if billed_images != 1 else ''})",
            extra_data={"idempotency_key_hash": hashlib.sha256(idempotency_key.strip().encode()).hexdigest()},
        ))
    response = DesignGenerationResponse(model=settings.OPENAI_IMAGE_MODEL, designs=urls)
    batch.status = "completed"
    batch.generated_count = len(urls)
    batch.charged_kobo = charged_kobo
    batch.result = response.model_dump(mode="json")
    db.commit()
    return response


@router.get("/pricing")
def get_generation_pricing(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    config = get_platform_config(db)["ai_billing"]
    used = db.query(AIDesign.id).filter(AIDesign.user_id == current_user.id).count()
    wallet = db.query(Wallet).filter(Wallet.user_id == current_user.id).first()
    free_remaining = max(0, int(config["free_quota"]) - used)
    return {
        "free_quota": int(config["free_quota"]),
        "successful_generations": used,
        "free_remaining": free_remaining,
        "price_kobo_per_image": int(config["price_kobo"]),
        "price_naira_per_image": int(config["price_kobo"]) / 100,
        "wallet_balance_kobo": wallet.balance_kobo if wallet else 0,
        "next_generation_cost_kobo": 0 if free_remaining else int(config["price_kobo"]),
    }


@router.get("/history", response_model=list[AIDesignOut])
def design_history(
    saved_only: bool = False,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(AIDesign).filter(AIDesign.user_id == current_user.id)
    if saved_only:
        query = query.filter(AIDesign.is_saved.is_(True))
    return query.order_by(AIDesign.created_at.desc()).offset(offset).limit(limit).all()


@router.patch("/history/{design_id}", response_model=AIDesignOut)
def update_design_history(
    design_id: int,
    payload: AIDesignUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    design = db.query(AIDesign).filter(AIDesign.id == design_id, AIDesign.user_id == current_user.id).first()
    if design is None:
        raise HTTPException(status_code=404, detail="Design not found.")
    design.is_saved = payload.is_saved
    db.commit()
    db.refresh(design)
    return design


@router.delete("/history/{design_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_design_history(
    design_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    design = db.query(AIDesign).filter(AIDesign.id == design_id, AIDesign.user_id == current_user.id).first()
    if design is None:
        raise HTTPException(status_code=404, detail="Design not found.")
    db.delete(design)
    db.commit()
