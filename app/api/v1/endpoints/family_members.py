from datetime import datetime, timezone
from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.family_member import FamilyMember
from app.models.measurement import Measurement
from app.models.user import User
from app.schemas.family_member import FamilyMemberCreate, FamilyMemberOut, FamilyMemberUpdate

router = APIRouter()
MAX_PROFILE_PHOTO_BYTES = 5 * 1024 * 1024
_IMAGE_FORMATS = {
    "image/jpeg": ("jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
    "image/png": ("png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    "image/webp": ("webp", lambda data: len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"),
}


@router.get("", response_model=list[FamilyMemberOut])
def list_family_members(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    archived: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(FamilyMember).filter(FamilyMember.user_id == user.id)
    query = query.filter(
        FamilyMember.archived_at.is_not(None)
        if archived
        else FamilyMember.archived_at.is_(None)
    )
    return (
        query
        .order_by(FamilyMember.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.post("", response_model=FamilyMemberOut, status_code=201)
def create_family_member(
    payload: FamilyMemberCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = FamilyMember(
        user_id=user.id,
        name=payload.name.strip(),
        gender=payload.gender,
        age_group=payload.age_group,
        preferences=payload.preferences,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/{member_id}", response_model=FamilyMemberOut)
def get_family_member(
    member_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(FamilyMember).filter(
        FamilyMember.id == member_id, FamilyMember.user_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Family member not found.")
    return row


@router.post("/{member_id}/photo", response_model=FamilyMemberOut)
async def upload_family_photo(
    member_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(FamilyMember).filter(
        FamilyMember.id == member_id, FamilyMember.user_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Family member not found.")
    image_type = _IMAGE_FORMATS.get((file.content_type or "").lower())
    if image_type is None:
        raise HTTPException(415, "Use a JPEG, PNG, or WebP profile photo.")
    content = await file.read(MAX_PROFILE_PHOTO_BYTES + 1)
    if len(content) > MAX_PROFILE_PHOTO_BYTES:
        raise HTTPException(413, "Profile photos must be 5 MB or smaller.")
    extension, validator = image_type
    if not validator(content):
        raise HTTPException(415, "The uploaded file is not a valid image of that type.")

    filename = f"{uuid.uuid4().hex}.{extension}"
    storage_root = settings.FAMILY_MEMBER_STORAGE_DIR.resolve()
    public_root = settings.PUBLIC_MEDIA_STORAGE_DIR.resolve()
    if storage_root == public_root or public_root in storage_root.parents:
        raise HTTPException(500, "Private profile photo storage is misconfigured.")
    directory = (storage_root / str(user.id)).resolve()
    if storage_root not in directory.parents:
        raise HTTPException(500, "Private profile photo storage is misconfigured.")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_bytes(content)
    old_key = row.profile_photo_key
    row.profile_photo_key = filename
    row.profile_photo_url = f"/family-members/{row.id}/photo"
    try:
        db.commit()
        db.refresh(row)
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    if old_key and old_key != filename:
        (directory / old_key).unlink(missing_ok=True)
    return row


@router.get("/{member_id}/photo")
def get_family_photo(
    member_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(FamilyMember).filter(
        FamilyMember.id == member_id, FamilyMember.user_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Family member not found.")
    if not row.profile_photo_key:
        raise HTTPException(404, "No family profile photo is saved.")
    directory = (settings.FAMILY_MEMBER_STORAGE_DIR / str(user.id)).resolve()
    path = (directory / row.profile_photo_key).resolve()
    if directory not in path.parents or not path.is_file():
        raise HTTPException(404, "Family profile photo not found.")
    media_type = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(path.suffix)
    return FileResponse(path, media_type=media_type, headers={
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.patch("/{member_id}", response_model=FamilyMemberOut)
def update_family_member(
    member_id: int,
    payload: FamilyMemberUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(FamilyMember).filter(
        FamilyMember.id == member_id, FamilyMember.user_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Family member not found.")
    update_data = payload.model_dump(exclude_unset=True)
    if (
        update_data.get("gender") is not None
        and update_data["gender"] != row.gender
        and db.query(Measurement.id)
        .filter(Measurement.family_member_id == row.id)
        .first()
    ):
        raise HTTPException(
            409,
            "The measurement template cannot change while this profile has saved measurements.",
        )
    for key, value in update_data.items():
        setattr(row, key, value.strip() if key == "name" and value is not None else value)
    db.commit()
    db.refresh(row)
    return row


@router.post("/{member_id}/archive", response_model=FamilyMemberOut)
def archive_family_member(
    member_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(FamilyMember).filter(
        FamilyMember.id == member_id, FamilyMember.user_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Family member not found.")
    if row.archived_at is None:
        row.archived_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(row)
    return row


@router.post("/{member_id}/restore", response_model=FamilyMemberOut)
def restore_family_member(
    member_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(FamilyMember).filter(
        FamilyMember.id == member_id, FamilyMember.user_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Family member not found.")
    if row.archived_at is not None:
        row.archived_at = None
        db.commit()
        db.refresh(row)
    return row


from datetime import datetime, timezone

