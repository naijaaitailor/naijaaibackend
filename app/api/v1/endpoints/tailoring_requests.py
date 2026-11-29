import secrets
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.address import Address
from app.models.measurement import Measurement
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
    delivery_address: str = Field(min_length=5, max_length=2000)


class TailoringStatusUpdate(BaseModel):
    status: str = Field(pattern="^(accepted|declined|processing|ready|completed|cancelled)$")
    note: str | None = Field(default=None, max_length=1000)


def _out(db: Session, row: TailoringRequest) -> dict:
    events = db.query(TailoringRequestEvent).filter(TailoringRequestEvent.request_id == row.id).order_by(TailoringRequestEvent.id).all()
    profile = db.query(Tailor).filter(Tailor.id == row.tailor_id).first()
    material = db.query(Product).filter(Product.id == row.product_id).first() if row.product_id else None
    return {
        "id": row.id, "request_number": row.request_number, "customer_id": row.customer_id, "tailor_id": row.tailor_id,
        "tailor_name": profile.business_name if profile else None, "tailor_user_id": profile.user_id if profile else None, "product_id": row.product_id, "variant_id": row.variant_id, "material_name": material.name if material else None,
        "material_quantity": row.material_quantity, "design_image_url": row.design_image_url,
        "measurement_id": row.measurement_id, "instructions": row.instructions, "delivery_address": row.delivery_address,
        "status": row.status, "created_at": row.created_at,
        "events": [{"status": e.status, "actor_id": e.actor_id, "note": e.note} for e in events],
    }


@router.post("", status_code=201)
def create_request(payload: TailoringRequestCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor).filter(Tailor.id == payload.tailor_id, Tailor.is_active.is_(True)).first()
    if not tailor or not tailor.user or not tailor.user.is_active:
        raise HTTPException(404, "Approved tailor profile not found.")
    if payload.measurement_id is not None and not db.query(Measurement.id).filter(Measurement.id == payload.measurement_id, Measurement.user_id == user.id).first():
        raise HTTPException(404, "Measurement profile not found.")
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
        delivery_address=payload.delivery_address, status="pending")
    db.add(row); db.flush()
    db.add(TailoringRequestEvent(request_id=row.id, actor_id=user.id, status="pending", note="Request submitted"))
    db.add(Notification(user_id=tailor.user_id, event_type="tailoring_request", title="New tailoring request", body=f"A customer submitted request {row.request_number}.", tailoring_request_id=row.id))
    db.commit(); db.refresh(row)
    return _out(db, row)


@router.get("")
def list_requests(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor.id).filter(Tailor.user_id == user.id).scalar()
    query = db.query(TailoringRequest)
    if not user.is_admin:
        query = query.filter((TailoringRequest.customer_id == user.id) | (TailoringRequest.tailor_id == tailor if tailor else False))
    rows = query.order_by(TailoringRequest.created_at.desc()).offset(offset).limit(limit).all()
    return [_out(db, row) for row in rows]


@router.get("/{request_id}")
def get_request(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(TailoringRequest).filter(TailoringRequest.id == request_id).first()
    if not row: raise HTTPException(404, "Tailoring request not found.")
    tailor = db.query(Tailor.id).filter(Tailor.id == row.tailor_id, Tailor.user_id == user.id).scalar()
    if user.id not in (row.customer_id, tailor) and not user.is_admin: raise HTTPException(403, "You cannot view this request.")
    return _out(db, row)


@router.patch("/{request_id}/status")
def update_request_status(request_id: int, payload: TailoringStatusUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(TailoringRequest).filter(TailoringRequest.id == request_id).with_for_update().first()
    if not row: raise HTTPException(404, "Tailoring request not found.")
    tailor_owner = db.query(Tailor.id).filter(Tailor.id == row.tailor_id, Tailor.user_id == user.id).scalar()
    tailor_steps = {"pending": {"accepted", "declined"}, "accepted": {"processing", "cancelled"}, "processing": {"ready", "cancelled"}, "ready": {"completed"}}
    if user.is_admin or tailor_owner:
        allowed = tailor_steps.get(row.status, set())
    elif user.id == row.customer_id:
        allowed = {"cancelled"} if row.status == "pending" else set()
    else:
        raise HTTPException(403, "You cannot update this request.")
    if payload.status not in allowed: raise HTTPException(409, f"Cannot change request from {row.status} to {payload.status}.")
    row.status = payload.status
    db.add(TailoringRequestEvent(request_id=row.id, actor_id=user.id, status=payload.status, note=payload.note))
    tailor_profile = db.query(Tailor).filter(Tailor.id == row.tailor_id).first()
    recipient_id = row.customer_id if tailor_owner or user.is_admin else (tailor_profile.user_id if tailor_profile else None)
    if recipient_id:
        db.add(Notification(user_id=recipient_id, event_type="order_update", title="Tailoring request update", body=f"Request {row.request_number} is now {payload.status}.", tailoring_request_id=row.id))
    db.commit(); db.refresh(row)
    return _out(db, row)

