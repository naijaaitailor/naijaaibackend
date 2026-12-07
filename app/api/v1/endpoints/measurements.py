from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.measurement import Measurement
from app.models.family_member import FamilyMember
from app.models.user import User
from app.schemas.measurement import (
    MeasurementCreateRequest,
    MeasurementResponse,
    MeasurementUpdateRequest,
)


router = APIRouter()


@router.post(
    "",
    response_model=MeasurementResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_measurement(
    payload: MeasurementCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    member = None
    if payload.family_member_id is not None:
        member = db.query(FamilyMember).filter(
            FamilyMember.id == payload.family_member_id,
            FamilyMember.user_id == current_user.id,
        ).first()
        if member is None:
            raise HTTPException(404, "Family member not found.")
        if member.archived_at is not None:
            raise HTTPException(409, "Restore this family profile before adding measurements.")
        if payload.gender is not None and payload.gender != member.gender:
            raise HTTPException(422, "Measurement template must match the family member profile.")
    measurement_data = payload.model_dump(exclude={"family_member_id"})
    measurement_data["gender"] = member.gender if member else payload.gender
    measurement = Measurement(
        user_id=current_user.id,
        family_member_id=payload.family_member_id,
        **measurement_data,
    )

    db.add(measurement)
    db.commit()
    db.refresh(measurement)

    return measurement


@router.get(
    "",
    response_model=list[MeasurementResponse],
)
def get_measurements(
    family_member_id: int | None = Query(default=None, gt=0),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Measurement).filter(Measurement.user_id == current_user.id)
    if family_member_id is not None:
        if not db.query(FamilyMember.id).filter(
            FamilyMember.id == family_member_id,
            FamilyMember.user_id == current_user.id,
        ).first():
            raise HTTPException(404, "Family member not found.")
        query = query.filter(Measurement.family_member_id == family_member_id)
    return (
        query
        .order_by(Measurement.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get(
    "/{measurement_id}",
    response_model=MeasurementResponse,
)
def get_measurement(
    measurement_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    measurement = (
        db.query(Measurement)
        .filter(
            Measurement.id == measurement_id,
            Measurement.user_id == current_user.id,
        )
        .first()
    )

    if not measurement:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Measurement not found.",
        )

    return measurement


@router.put(
    "/{measurement_id}",
    response_model=MeasurementResponse,
)
def update_measurement(
    measurement_id: int,
    payload: MeasurementUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    measurement = (
        db.query(Measurement)
        .filter(
            Measurement.id == measurement_id,
            Measurement.user_id == current_user.id,
        )
        .first()
    )

    if not measurement:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Measurement not found.",
        )

    update_data = payload.model_dump(exclude_unset=True)

    if "family_member_id" in update_data:
        raise HTTPException(422, "A saved measurement cannot be moved to another family profile.")

    for field, value in update_data.items():
        setattr(measurement, field, value)

    db.commit()
    db.refresh(measurement)

    return measurement


@router.delete(
    "/{measurement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_measurement(
    measurement_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    measurement = (
        db.query(Measurement)
        .filter(
            Measurement.id == measurement_id,
            Measurement.user_id == current_user.id,
        )
        .first()
    )

    if not measurement:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Measurement not found.",
        )

    db.delete(measurement)
    db.commit()

    return None
