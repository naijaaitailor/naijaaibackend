
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.tailor import Tailor
from app.models.user import User
from app.services.platform_service import audit_admin_action
from app.schemas.tailor import (
    TailorRegistrationRequest,
    TailorResponse,
    TailorUpdateRequest,
)

router = APIRouter()


@router.get("", response_model=list[TailorResponse])
def find_tailors(
    state: str | None = Query(default=None, min_length=2, max_length=100),
    lga: str | None = Query(default=None, min_length=2, max_length=100),
    specialization: str | None = Query(default=None, min_length=2, max_length=100),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Browse active tailor profiles, optionally filtering by location or craft."""
    query = db.query(Tailor).join(User).filter(
        Tailor.is_active.is_(True),
        User.is_active.is_(True),
    )
    if state:
        query = query.filter(Tailor.state.ilike(state.strip()))
    if lga:
        query = query.filter(Tailor.lga.ilike(lga.strip()))
    if specialization:
        query = query.filter(Tailor.specialization.ilike(f"%{specialization.strip()}%"))
    return query.order_by(Tailor.business_name.asc()).offset(offset).limit(limit).all()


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
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access is required.")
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
def admin_tailor_applications(status_filter: str | None = Query(default=None, alias="status", pattern="^(pending|approved|suspended)$"), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access is required.")
    query = db.query(Tailor)
    if status_filter:
        query = query.filter(Tailor.approval_status == status_filter)
    return query.order_by(Tailor.created_at.desc()).offset(offset).limit(limit).all()
