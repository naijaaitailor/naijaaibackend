import secrets
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.admin_permissions import admin_role, require_admin
from app.dependencies.auth import get_current_user
from app.models.address import Address
from app.models.measurement import Measurement
from app.models.family_member import FamilyMember
from app.models.marketplace import Product
from app.models.seller_marketplace import ProductVariant, SellerApplication
from app.models.tailor import Tailor
from app.models.tailoring_request import TailoringRequest, TailoringRequestEvent
from app.models.user import User
from app.models.messaging import Notification

router = APIRouter()


class TailoringRequestCreate(BaseModel):
    tailor_id: int
    product_id: int | None = None
    variant_id: int | None = None
    material_quantity: int | None = Field(default=None, ge=1, le=100)
    design_image_url: str | None = Field(default=None, max_length=1000)
    measurement_id: int | None = None
    instructions: str | None = Field(default=None, max_length=3000)
    garment_type: str | None = Field(default=None, max_length=100)
    material_type: str | None = Field(default=None, max_length=100)
    complexity: str | None = Field(default=None, max_length=40)
    delivery_address: str = Field(min_length=5, max_length=2000)


class TailoringStatusUpdate(BaseModel):
    status: str = Field(pattern="^(accepted|declined|processing|ready|completed|cancelled)$")
    note: str | None = Field(default=None, max_length=1000)


class ProgressUpdate(BaseModel):
    stage: str = Field(pattern="^(measurements_received|material_preparation|cutting|sewing|fitting|finishing|ready_for_collection|ready_for_delivery)$")
    estimated_completion_at: datetime | None = None
    note: str | None = Field(default=None, max_length=1000)


def _out(db: Session, row: TailoringRequest, *, redact_sensitive: bool = False) -> dict:
    events = db.query(TailoringRequestEvent).filter(TailoringRequestEvent.request_id == row.id).order_by(TailoringRequestEvent.id).all()
    profile = db.query(Tailor).filter(Tailor.id == row.tailor_id).first()
    material = db.query(Product).filter(Product.id == row.product_id).first() if row.product_id else None
    measurement = (
        db.query(Measurement)
        .filter(
            Measurement.id == row.measurement_id,
            Measurement.user_id == row.customer_id,
        )
        .first()
        if row.measurement_id
        else None
    )
    measurement_fields = (
        "chest", "waist", "hip", "shoulder", "sleeve_length", "shirt_length",
        "trouser_length", "neck", "inseam", "thigh", "wrist", "bust",
        "underbust", "dress_length", "skirt_length", "arm_circumference",
    )
    measurement_profile = None
    if measurement and not redact_sensitive:
        measurement_profile = {
            "id": measurement.id,
            "name": measurement.name,
            "gender": measurement.gender,
            "unit": measurement.unit,
            "values": {
                field: getattr(measurement, field)
                for field in measurement_fields
                if getattr(measurement, field) is not None
            },
            "extra_measurements": measurement.extra_measurements or {},
        }
    return {
        "id": row.id, "request_number": row.request_number, "customer_id": row.customer_id, "tailor_id": row.tailor_id,
        "tailor_name": profile.business_name if profile else None, "tailor_user_id": profile.user_id if profile else None, "product_id": row.product_id, "variant_id": row.variant_id, "material_name": material.name if material else None,
        "material_quantity": row.material_quantity, "design_image_url": row.design_image_url,
        "measurement_id": row.measurement_id, "measurement_profile": measurement_profile,
        "instructions": None if redact_sensitive else row.instructions,
        "delivery_address": "[REDACTED]" if redact_sensitive else row.delivery_address,
        "garment_type": row.garment_type, "material_type": row.material_type, "complexity": row.complexity,
        "status": row.status, "progress_stage": row.progress_stage,
        "estimated_completion_at": row.estimated_completion_at, "created_at": row.created_at,
        "payment_status": row.payment_status, "payment_amount_kobo": row.payment_amount_kobo,
        "events": [{"status": e.status, "actor_id": e.actor_id, "note": e.note, "created_at": e.created_at} for e in events],
    }


@router.post("", status_code=201)
def create_request(payload: TailoringRequestCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor).filter(Tailor.id == payload.tailor_id, Tailor.is_active.is_(True)).first()
    if not tailor or not tailor.user or not tailor.user.is_active:
        raise HTTPException(404, "Approved tailor profile not found.")
    if payload.measurement_id is not None:
        measurement = db.query(Measurement).filter(
            Measurement.id == payload.measurement_id,
            Measurement.user_id == user.id,
        ).first()
        if measurement is None:
            raise HTTPException(404, "Measurement profile not found.")
        if measurement.family_member_id is not None and db.query(FamilyMember.id).filter(
            FamilyMember.id == measurement.family_member_id,
            FamilyMember.user_id == user.id,
            FamilyMember.archived_at.is_not(None),
        ).first():
            raise HTTPException(409, "Restore this family profile before using its measurements in a new request.")
    if payload.product_id is not None:
        product = db.query(Product).filter(Product.id == payload.product_id, Product.is_active.is_(True)).first()
        if not product or not db.query(SellerApplication.id).filter(SellerApplication.user_id == product.seller_id, SellerApplication.status == "approved").first():
            raise HTTPException(404, "Selected material is unavailable.")
        if payload.variant_id is not None and not db.query(ProductVariant.id).filter(ProductVariant.id == payload.variant_id, ProductVariant.product_id == product.id).first():
            raise HTTPException(404, "Selected material option not found.")
    elif payload.variant_id is not None or payload.material_quantity is not None:
        raise HTTPException(422, "Material options require a product selection.")
    row = TailoringRequest(request_number="TAIL-" + secrets.token_hex(5).upper(), customer_id=user.id,
        tailor_id=tailor.id, product_id=payload.product_id, variant_id=payload.variant_id,
        material_quantity=payload.material_quantity, design_image_url=payload.design_image_url,
        measurement_id=payload.measurement_id, instructions=payload.instructions,
        delivery_address=payload.delivery_address, garment_type=payload.garment_type,
        material_type=payload.material_type, complexity=payload.complexity, status="pending")
    db.add(row); db.flush()
    db.add(TailoringRequestEvent(request_id=row.id, actor_id=user.id, status="pending", note="Request submitted"))
    db.add(Notification(user_id=tailor.user_id, event_type="tailoring_request", title="New tailoring request", body=f"A customer submitted request {row.request_number}.", tailoring_request_id=row.id))
    db.commit(); db.refresh(row)
    return _out(db, row)


@router.get("")
def list_requests(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor.id).filter(Tailor.user_id == user.id).scalar()
    query = db.query(TailoringRequest)
    if user.is_admin:
        require_admin(user, "tailors:read")
    else:
        query = query.filter((TailoringRequest.customer_id == user.id) | (TailoringRequest.tailor_id == tailor if tailor else False))
    rows = query.order_by(TailoringRequest.created_at.desc()).offset(offset).limit(limit).all()
    redact = user.is_admin and admin_role(user) == "read_only_auditor"
    return [_out(db, row, redact_sensitive=redact) for row in rows]


@router.get("/{request_id}")
def get_request(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(TailoringRequest).filter(TailoringRequest.id == request_id).first()
    if not row: raise HTTPException(404, "Tailoring request not found.")
    is_assigned_tailor = db.query(Tailor.id).filter(
        Tailor.id == row.tailor_id, Tailor.user_id == user.id
    ).first() is not None
    if user.id != row.customer_id and not is_assigned_tailor:
        if not user.is_admin:
            raise HTTPException(403, "You cannot view this request.")
        require_admin(user, "tailors:read")
    redact = user.is_admin and admin_role(user) == "read_only_auditor"
    return _out(db, row, redact_sensitive=redact)


@router.patch("/{request_id}/status")
def update_request_status(request_id: int, payload: TailoringStatusUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(TailoringRequest).filter(TailoringRequest.id == request_id).with_for_update().first()
    if not row: raise HTTPException(404, "Tailoring request not found.")
    tailor_owner = db.query(Tailor.id).filter(Tailor.id == row.tailor_id, Tailor.user_id == user.id).scalar()
    tailor_steps = {"pending": {"accepted", "declined"}, "accepted": {"processing", "cancelled"}, "processing": {"ready", "cancelled"}, "ready": set()}
    if user.is_admin:
        require_admin(user, "tailors:manage")
        allowed = tailor_steps.get(row.status, set())
    elif tailor_owner:
        allowed = tailor_steps.get(row.status, set())
    elif user.id == row.customer_id:
        allowed = {"cancelled"} if row.status == "pending" else ({"completed"} if row.status == "ready" and row.payment_status == "success" else set())
    else:
        raise HTTPException(403, "You cannot update this request.")
    if payload.status not in allowed: raise HTTPException(409, f"Cannot change request from {row.status} to {payload.status}.")
    row.status = payload.status
    if payload.status == "ready": row.progress_stage = row.progress_stage or "ready_for_collection"
    db.add(TailoringRequestEvent(request_id=row.id, actor_id=user.id, status=payload.status, note=payload.note))
    tailor_profile = db.query(Tailor).filter(Tailor.id == row.tailor_id).first()
    recipient_id = row.customer_id if tailor_owner or user.is_admin else (tailor_profile.user_id if tailor_profile else None)
    if recipient_id:
        db.add(Notification(user_id=recipient_id, event_type="order_update", title="Tailoring request update", body=f"Request {row.request_number} is now {payload.status}.", tailoring_request_id=row.id))
    if payload.status == "completed":
        from app.models.commission import CommissionRecord
        from app.models.tailoring_pricing import TailoringQuotation
        from app.services.financial_ledger_service import release_provider_earnings
        quotation = db.query(TailoringQuotation).filter_by(tailoring_request_id=row.id, status="paid").order_by(TailoringQuotation.version.desc()).with_for_update().first()
        commission = db.query(CommissionRecord).filter_by(source_type="tailoring_quotation", source_id=quotation.id).with_for_update().first() if quotation else None
        if row.payment_status != "success" or quotation is None or commission is None:
            raise HTTPException(409, "A paid tailoring request with a frozen commission snapshot is required before releasing earnings.")
        release_provider_earnings(db, source_type="tailoring_quotation", source_id=quotation.id,
            provider_user_id=commission.provider_user_id,
            net_kobo=commission.gross_kobo - commission.commission_kobo,
            commission_kobo=commission.commission_kobo)
    db.commit(); db.refresh(row)
    return _out(db, row)


@router.patch("/{request_id}/progress")
def update_order_progress(request_id: int, payload: ProgressUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(TailoringRequest).filter_by(id=request_id).with_for_update().first()
    if row is None: raise HTTPException(404, "Tailoring request not found.")
    tailor_owner = db.query(Tailor.id).filter(Tailor.id == row.tailor_id, Tailor.user_id == user.id, Tailor.is_active.is_(True), Tailor.approval_status == "approved").first()
    if tailor_owner is None:
        if not user.is_admin: raise HTTPException(403, "Only the assigned approved tailor can update progress.")
        require_admin(user, "tailors:manage")
    if row.payment_status != "success": raise HTTPException(409, "Progress updates require confirmed payment.")
    stages = ["measurements_received", "material_preparation", "cutting", "sewing", "fitting", "finishing", "ready_for_collection", "ready_for_delivery"]
    current = stages.index(row.progress_stage) if row.progress_stage in stages else -1
    requested = stages.index(payload.stage)
    # Fitting is optional: permit a one-step advance over it, but no other skips.
    allowed_next = current + 1
    if allowed_next < len(stages) and stages[allowed_next] == "fitting": allowed_next += 1
    if requested not in {current, allowed_next}:
        raise HTTPException(409, "Progress must follow the tailoring sequence; fitting may be skipped when not applicable.")
    if payload.estimated_completion_at is not None:
        eta = payload.estimated_completion_at
        if eta.tzinfo is None: raise HTTPException(422, "Estimated completion must include a timezone.")
        if eta <= datetime.now(timezone.utc): raise HTTPException(422, "Estimated completion must be in the future.")
        row.estimated_completion_at = eta
    row.progress_stage = payload.stage
    row.status = "ready" if payload.stage in {"ready_for_collection", "ready_for_delivery"} else "processing"
    db.add(TailoringRequestEvent(request_id=row.id, actor_id=user.id, status=payload.stage, note=payload.note))
    db.commit(); db.refresh(row)
    return _out(db, row)

