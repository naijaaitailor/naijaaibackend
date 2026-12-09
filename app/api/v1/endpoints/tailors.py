
import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from sqlalchemy import func
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from math import asin, cos, radians, sin, sqrt

from app.core.database import get_db
from app.core.admin_permissions import require_admin
from app.core.config import settings
from app.dependencies.auth import get_current_user
from app.core.security import decode_access_token
from app.models.tailor import Tailor, TailorPortfolioEntry
from app.models.user import User
from app.models.tailor import TailorReview
from sqlalchemy import func
from app.services.platform_service import get_platform_config
from pydantic import BaseModel, Field
from app.services.platform_service import audit_admin_action
from app.schemas.tailor import (
    TailorRegistrationRequest,
    TailorDirectoryResponse,
    TailorResponse,
    TailorUpdateRequest,
)

router = APIRouter()

PORTFOLIO_MAX_BYTES = 8 * 1024 * 1024
PORTFOLIO_FORMATS = {"JPEG", "PNG", "WEBP"}
class TailorApplicationReview(BaseModel):
    status: str = Field(pattern="^(approved|rejected|suspended)$")
    reason: str = Field(min_length=3, max_length=500)


def _portfolio_out(row: TailorPortfolioEntry) -> dict:
    return {"id": row.id, "tailor_id": row.tailor_id, "title": row.title,
        "description": row.description, "category": row.category,
        "specializations": row.specializations or [], "status": row.status,
        "archived": row.archived_at is not None,
        "images": [{"index": i, "url": f"/api/v1/tailors/{row.tailor_id}/portfolio/{row.id}/images/{i}"}
                   for i, _ in enumerate(row.images or [])],
        "created_at": row.created_at, "updated_at": row.updated_at}


def _store_portfolio_upload(upload: UploadFile) -> dict:
    if upload.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(415, "Portfolio images must be JPEG, PNG, or WebP files.")
    data = upload.file.read(PORTFOLIO_MAX_BYTES + 1)
    if not data or len(data) > PORTFOLIO_MAX_BYTES:
        raise HTTPException(413, "Portfolio image is empty or exceeds the 8 MB limit.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in PORTFOLIO_FORMATS or image.width > 10000 or image.height > 10000:
                raise HTTPException(415, "Portfolio image content is invalid or too large.")
            image.load()
            safe = io.BytesIO()
            image.convert("RGB").save(safe, format="JPEG", quality=90, optimize=True)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(400, "Uploaded portfolio file is not a valid image.") from exc
    root = Path(settings.TAILOR_PORTFOLIO_STORAGE_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.jpg"
    (root / filename).write_bytes(safe.getvalue())
    return {"filename": filename, "content_type": "image/jpeg"}


class TailorReviewCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    body: str | None = Field(default=None, max_length=2000)
    tailoring_request_id: int = Field(gt=0)


@router.get("", response_model=list[TailorDirectoryResponse])
def find_tailors(
    q: str | None = Query(default=None, min_length=2, max_length=120),
    state: str | None = Query(default=None, min_length=2, max_length=100),
    lga: str | None = Query(default=None, min_length=2, max_length=100),
    specialization: str | None = Query(default=None, min_length=2, max_length=100),
    latitude: float | None = Query(default=None, ge=-90, le=90),
    longitude: float | None = Query(default=None, ge=-180, le=180),
    radius_km: float | None = Query(default=None, gt=0, le=500),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Browse active tailor profiles, optionally filtering by location or craft."""
    query = db.query(Tailor).join(User).filter(
        Tailor.is_active.is_(True),
        Tailor.approval_status == "approved",
        User.is_active.is_(True),
    )
    if (latitude is None) != (longitude is None):
        raise HTTPException(422, "Latitude and longitude must be provided together.")
    if q:
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Tailor.business_name.ilike(term),
                Tailor.bio.ilike(term),
                Tailor.specialization.ilike(term),
            )
        )
    if state:
        query = query.filter(Tailor.state.ilike(state.strip()))
    if lga:
        query = query.filter(Tailor.lga.ilike(lga.strip()))
    if specialization:
        query = query.filter(Tailor.specialization.ilike(f"%{specialization.strip()}%"))
    rows = query.order_by(Tailor.business_name.asc()).all() if latitude is not None and longitude is not None else query.order_by(Tailor.business_name.asc()).offset(offset).limit(limit).all()
    discovery = get_platform_config(db).get("discovery", {})
    effective_radius = radius_km if radius_km is not None else float(discovery.get("nearby_radius_km", 50))
    result = []
    for row in rows:
        distance = None
        if latitude is not None and longitude is not None and row.business_latitude is not None and row.business_longitude is not None:
            lat1, lat2 = radians(latitude), radians(row.business_latitude)
            dlat, dlon = radians(row.business_latitude - latitude), radians(row.business_longitude - longitude)
            a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
            distance = 6371.0088 * 2 * asin(sqrt(a))
            if distance > effective_radius:
                continue
        average, count = db.query(func.avg(TailorReview.rating), func.count(TailorReview.id)).filter(TailorReview.tailor_id == row.id, TailorReview.is_visible.is_(True)).first()
        result.append({"id": row.id, "user_id": row.user_id, "business_name": row.business_name, "bio": row.bio,
            "profile_photo_url": row.profile_photo_url, "state": row.state, "lga": row.lga,
            "years_of_experience": row.years_of_experience, "specialization": row.specialization,
            "is_active": row.is_active, "approval_status": row.approval_status,
            "business_latitude": row.business_latitude, "business_longitude": row.business_longitude,
            "average_rating": float(average) if average is not None else None, "review_count": count,
            "distance_km": round(distance, 2) if distance is not None else None})
    return result[offset:offset + limit] if latitude is not None and longitude is not None else result


@router.post(
    "/register",
    response_model=TailorResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_as_tailor(
    payload: TailorRegistrationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        existing_tailor = (
            db.query(Tailor)
            .filter(Tailor.user_id == current_user.id)
            .first()
        )

        if existing_tailor:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are already registered as a tailor.",
            )

        tailor = Tailor(
            user_id=current_user.id,
            business_name=payload.business_name,
            bio=payload.bio,
            profile_photo_url=payload.profile_photo_url,
            state=payload.state,
            lga=payload.lga,
            address=payload.address,
            years_of_experience=payload.years_of_experience,
            specialization=payload.specialization,
            business_latitude=payload.business_latitude,
            business_longitude=payload.business_longitude,
            is_active=False,
            approval_status="pending",
        )

        current_user.role_tailor = True
        db.add(tailor)
        db.commit()
        db.refresh(tailor)

        return tailor

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tailor registration conflicted with an existing record.",
        ) from exc

    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Tailor registration could not be saved. Please try again.",
        ) from exc


@router.get(
    "/me",
    response_model=TailorResponse,
)
def get_my_tailor_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    tailor = (
        db.query(Tailor)
        .filter(Tailor.user_id == current_user.id)
        .first()
    )

    if not tailor:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tailor profile not found. Register as a tailor first.",
        )

    return tailor


@router.put(
    "/me",
    response_model=TailorResponse,
)
def update_my_tailor_profile(
    payload: TailorUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    tailor = (
        db.query(Tailor)
        .filter(Tailor.user_id == current_user.id)
        .first()
    )

    if not tailor:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tailor profile not found. Register as a tailor first.",
        )

    try:
        update_data = payload.model_dump(exclude_unset=True)

        for field, value in update_data.items():
            setattr(tailor, field, value)

        db.commit()
        db.refresh(tailor)

        return tailor

    except Exception:
        db.rollback()
        raise


@router.patch("/{tailor_id}/approval", response_model=TailorResponse)
def set_tailor_approval(tailor_id: int, is_active: bool, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_admin(current_user, "tailors:manage")
    tailor = db.query(Tailor).filter(Tailor.id == tailor_id).first()
    if not tailor:
        raise HTTPException(status_code=404, detail="Tailor profile not found.")
    tailor.is_active = is_active
    tailor.approval_status = "approved" if is_active else "suspended"
    audit_admin_action(db, current_user.id, "tailor.approved" if is_active else "tailor.suspended", "tailor", tailor.id)
    db.commit()
    db.refresh(tailor)
    return tailor


@router.get("/admin/applications")
def admin_tailor_applications(status_filter: str | None = Query(default=None, alias="status", pattern="^(pending|approved|rejected|suspended)$"), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_admin(current_user, "tailors:read")
    query = db.query(Tailor)
    if status_filter:
        query = query.filter(Tailor.approval_status == status_filter)
    return query.order_by(Tailor.created_at.desc()).offset(offset).limit(limit).all()


@router.patch("/admin/applications/{tailor_id}")
def review_tailor_application(tailor_id: int, payload: TailorApplicationReview,
                              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "tailors:manage")
    tailor = db.query(Tailor).filter(Tailor.id == tailor_id).with_for_update().first()
    if tailor is None:
        raise HTTPException(404, "Tailor application not found.")
    tailor.approval_status = payload.status
    tailor.is_active = payload.status == "approved"
    audit_admin_action(db, user.id, f"tailor.application.{payload.status}", "tailor", tailor.id,
                       {"reason": payload.reason})
    db.commit()
    return {"id": tailor.id, "approval_status": tailor.approval_status, "is_active": tailor.is_active}


@router.post("/{tailor_id}/reviews", status_code=201)
def create_tailor_review(tailor_id: int, payload: TailorReviewCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.tailoring_request import TailoringRequest
    rating = payload.rating
    body = payload.body
    request_id = payload.tailoring_request_id
    tailor = db.query(Tailor).filter(Tailor.id == tailor_id, Tailor.approval_status == "approved", Tailor.is_active.is_(True)).first()
    if not tailor:
        raise HTTPException(404, "Approved tailor profile not found.")
    if request_id is not None:
        request = db.query(TailoringRequest).filter(TailoringRequest.id == request_id, TailoringRequest.customer_id == current_user.id, TailoringRequest.tailor_id == tailor_id, TailoringRequest.status == "completed").first()
        if not request:
            raise HTTPException(403, "A completed tailoring request is required to review this tailor.")
    existing = db.query(TailorReview).filter(TailorReview.customer_id == current_user.id, TailorReview.tailor_id == tailor_id, TailorReview.tailoring_request_id == request_id).first()
    if existing:
        raise HTTPException(409, "A review already exists for this request.")
    review = TailorReview(customer_id=current_user.id, tailor_id=tailor_id, tailoring_request_id=request_id, rating=rating, body=body)
    db.add(review); db.commit(); db.refresh(review)
    return {"id": review.id, "tailor_id": review.tailor_id, "customer_id": review.customer_id, "rating": review.rating, "body": review.body, "created_at": review.created_at}


@router.get("/{tailor_id}/reviews")
def list_tailor_reviews(tailor_id: int, offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    tailor = db.query(Tailor.id).filter(Tailor.id == tailor_id, Tailor.approval_status == "approved", Tailor.is_active.is_(True)).first()
    if not tailor: raise HTTPException(404, "Approved tailor profile not found.")
    rows = db.query(TailorReview).filter(TailorReview.tailor_id == tailor_id, TailorReview.is_visible.is_(True)).order_by(TailorReview.created_at.desc()).offset(offset).limit(limit).all()
    return [{"id": r.id, "rating": r.rating, "body": r.body, "created_at": r.created_at} for r in rows]


@router.get("/{tailor_id:int}/portfolio")
def list_portfolio(tailor_id: int, category: str | None = Query(default=None, max_length=100),
                   offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
                   db: Session = Depends(get_db)):
    tailor = db.query(Tailor).filter(Tailor.id == tailor_id, Tailor.is_active.is_(True), Tailor.approval_status == "approved").first()
    if tailor is None: raise HTTPException(404, "Approved tailor profile not found.")
    query = db.query(TailorPortfolioEntry).filter(TailorPortfolioEntry.tailor_id == tailor_id,
        TailorPortfolioEntry.status == "approved", TailorPortfolioEntry.archived_at.is_(None))
    if category: query = query.filter(TailorPortfolioEntry.category.ilike(category.strip()))
    rows = query.order_by(TailorPortfolioEntry.created_at.desc()).offset(offset).limit(limit).all()
    average, count = db.query(func.avg(TailorReview.rating), func.count(TailorReview.id)).filter(TailorReview.tailor_id == tailor_id, TailorReview.is_visible.is_(True)).first()
    return {"tailor_id": tailor_id, "average_rating": float(average) if average is not None else None,
        "review_count": count, "entries": [_portfolio_out(row) for row in rows]}


@router.get("/me/portfolio")
def my_portfolio(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor).filter_by(user_id=user.id).first()
    if tailor is None: raise HTTPException(404, "Tailor profile not found.")
    rows = db.query(TailorPortfolioEntry).filter_by(tailor_id=tailor.id).order_by(TailorPortfolioEntry.created_at.desc()).all()
    return [_portfolio_out(row) for row in rows]


@router.get("/admin/portfolio")
def admin_list_portfolios(status_filter: str | None = Query(default=None, alias="status", pattern="^(pending|approved|rejected)$"),
                          offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100),
                          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "tailors:read")
    query = db.query(TailorPortfolioEntry)
    if status_filter:
        query = query.filter(TailorPortfolioEntry.status == status_filter)
    return [_portfolio_out(row) for row in query.order_by(TailorPortfolioEntry.created_at.desc()).offset(offset).limit(limit).all()]


@router.post("/me/portfolio", status_code=201)
def create_portfolio_entry(title: str = Form(min_length=2, max_length=140), category: str = Form(min_length=2, max_length=100),
                           description: str | None = Form(default=None, max_length=3000),
                           specializations: list[str] = Form(default=[]), files: list[UploadFile] = File(...),
                           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor).filter(Tailor.user_id == user.id, Tailor.is_active.is_(True), Tailor.approval_status == "approved").first()
    if tailor is None: raise HTTPException(403, "Approved active tailor profile required.")
    if not 1 <= len(files) <= 8: raise HTTPException(422, "Upload between 1 and 8 portfolio images.")
    cleaned = [value.strip() for value in specializations if value.strip()]
    if len(cleaned) > 12 or any(len(value) > 80 for value in cleaned): raise HTTPException(422, "Use at most 12 specializations, each 80 characters or fewer.")
    stored = [_store_portfolio_upload(upload) for upload in files]
    row = TailorPortfolioEntry(tailor_id=tailor.id, title=title.strip(), description=description.strip() if description else None,
        category=category.strip(), specializations=cleaned, images=stored, status="pending")
    db.add(row); db.commit(); db.refresh(row)
    return _portfolio_out(row)


class PortfolioUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=140)
    description: str | None = Field(default=None, max_length=3000)
    category: str | None = Field(default=None, min_length=2, max_length=100)
    specializations: list[str] | None = Field(default=None, max_length=12)


@router.patch("/me/portfolio/{entry_id}")
def edit_portfolio_entry(entry_id: int, payload: PortfolioUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor).filter_by(user_id=user.id).first()
    row = db.query(TailorPortfolioEntry).filter_by(id=entry_id, tailor_id=tailor.id if tailor else -1).with_for_update().first()
    if row is None: raise HTTPException(404, "Portfolio entry not found.")
    if row.archived_at is not None: raise HTTPException(409, "Restore an archived entry before editing it.")
    values = payload.model_dump(exclude_unset=True)
    if "specializations" in values:
        values["specializations"] = [v.strip() for v in values["specializations"] if v.strip()]
        if any(len(v) > 80 for v in values["specializations"]): raise HTTPException(422, "Specializations are limited to 80 characters.")
    for key, value in values.items(): setattr(row, key, value.strip() if isinstance(value, str) else value)
    row.status = "pending"
    db.commit(); db.refresh(row)
    return _portfolio_out(row)


@router.post("/me/portfolio/{entry_id}/archive")
def archive_portfolio_entry(entry_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    tailor = db.query(Tailor).filter_by(user_id=user.id).first()
    row = db.query(TailorPortfolioEntry).filter_by(id=entry_id, tailor_id=tailor.id if tailor else -1).with_for_update().first()
    if row is None: raise HTTPException(404, "Portfolio entry not found.")
    row.archived_at = datetime.now(timezone.utc); db.commit()
    return {"id": row.id, "archived": True}


@router.get("/{tailor_id}/portfolio/{entry_id}/images/{image_index}")
def portfolio_image(tailor_id: int, entry_id: int, image_index: int,
                    request: Request,
                    db: Session = Depends(get_db)):
    row = db.query(TailorPortfolioEntry).filter_by(id=entry_id, tailor_id=tailor_id).first()
    if row is None or image_index < 0 or image_index >= len(row.images or []): raise HTTPException(404, "Portfolio image not found.")
    if row.archived_at is not None: raise HTTPException(404, "Portfolio image not found.")
    if row.status != "approved":
        authorization = request.headers.get("authorization", "")
        token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        user_id = decode_access_token(token) if token else None
        user = db.query(User).filter(User.id == int(user_id or 0), User.is_active.is_(True), User.is_admin.is_(True)).first()
        if user is None:
            raise HTTPException(404, "Portfolio image not found.")
        require_admin(user, "tailors:read")
        audit_admin_action(db, user.id, "tailor.portfolio.image.viewed", "tailor_portfolio_entry", row.id)
        db.commit()
    filename = row.images[image_index].get("filename", "")
    if Path(filename).name != filename or not filename.endswith(".jpg"): raise HTTPException(404, "Portfolio image not found.")
    root = Path(settings.TAILOR_PORTFOLIO_STORAGE_DIR).resolve()
    target = (root / filename).resolve()
    if target.parent != root or not target.is_file(): raise HTTPException(404, "Portfolio image not found.")
    return FileResponse(target, media_type="image/jpeg", filename=filename)


@router.patch("/admin/portfolio/{entry_id}/moderation")
def moderate_portfolio(entry_id: int, status_value: str = Query(alias="status", pattern="^(approved|rejected)$"),
                       payload: dict | None = Body(default=None),
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "tailors:manage")
    row = db.query(TailorPortfolioEntry).filter_by(id=entry_id).with_for_update().first()
    if row is None: raise HTTPException(404, "Portfolio entry not found.")
    row.status = status_value
    reason = (payload or {}).get("reason", "Administrator portfolio moderation")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise HTTPException(422, "Moderation reason must contain 3 to 500 characters.")
    audit_admin_action(db, user.id, f"tailor.portfolio.{status_value}", "tailor_portfolio_entry", row.id, {"reason": reason.strip()})
    db.commit(); db.refresh(row)
    return _portfolio_out(row)
