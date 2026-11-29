from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.address import Address
from app.models.profile import Profile
from app.models.user import User
from app.schemas.profile import (
    AddressResponse,
    AddressUpdateRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    UserProfileResponse,
)

router = APIRouter()


@router.get("/me/profile", response_model=UserProfileResponse)
def get_my_profile(
    current_user: User = Depends(get_current_user),
):
    return current_user


@router.put("/me/profile", response_model=ProfileResponse)
def update_my_profile(
    payload: ProfileUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    profile = (
        db.query(Profile)
        .filter(Profile.user_id == current_user.id)
        .first()
    )

    if profile is None:
        profile = Profile(user_id=current_user.id)
        db.add(profile)

    if payload.full_name is not None:
        profile.full_name = payload.full_name

    if payload.profile_photo_url is not None:
        profile.profile_photo_url = payload.profile_photo_url

    db.commit()
    db.refresh(profile)

    return profile


@router.put("/me/address", response_model=AddressResponse)
def update_my_address(
    payload: AddressUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    address = (
        db.query(Address)
        .filter(Address.user_id == current_user.id)
        .first()
    )

    if address is None:
        address = Address(user_id=current_user.id)
        db.add(address)

    if payload.nationality is not None:
        address.nationality = payload.nationality

    if payload.state is not None:
        address.state = payload.state

    if payload.lga is not None:
        address.lga = payload.lga

    if payload.ward is not None:
        address.ward = payload.ward

    if payload.street_1 is not None:
        address.street_1 = payload.street_1

    if payload.street_2 is not None:
        address.street_2 = payload.street_2

    db.commit()
    db.refresh(address)

    return address
