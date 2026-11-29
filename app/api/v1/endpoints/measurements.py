from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.measurement import Measurement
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
    measurement = Measurement(
        user_id=current_user.id,
        name=payload.name,
        chest=payload.chest,
        waist=payload.waist,
        hip=payload.hip,
        shoulder=payload.shoulder,
        sleeve_length=payload.sleeve_length,
        shirt_length=payload.shirt_length,
        trouser_length=payload.trouser_length,
        neck=payload.neck,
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
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return (
        db.query(Measurement)
        .filter(Measurement.user_id == current_user.id)
        .order_by(Measurement.created_at.desc())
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