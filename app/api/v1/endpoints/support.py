import hashlib
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.admin_permissions import require_admin
from app.dependencies.auth import get_current_user
from app.models.engagement import SupportMessage
from app.models.user import User
from app.schemas.engagement import SupportMessageCreate, SupportMessageOut, SupportMessageStatus
from app.services.platform_service import audit_admin_action

router = APIRouter()


@router.post("/messages", response_model=SupportMessageOut, status_code=201)
def create_support_message(payload: SupportMessageCreate, request: Request, db: Session = Depends(get_db)):
    # Retain only a one-way fingerprint for abuse throttling; raw IP addresses are not stored.
    address = request.client.host if request.client else "unknown"
    fingerprint = hashlib.sha256(address.encode("utf-8")).hexdigest()
    recent = db.query(SupportMessage.id).filter(
        SupportMessage.requester_fingerprint == fingerprint,
        SupportMessage.created_at >= datetime.now(timezone.utc) - timedelta(hours=1),
    ).count()
    if recent >= 5:
        raise HTTPException(status_code=429, detail="Too many messages. Please try again later.")
    row = SupportMessage(
        name=payload.name.strip(),
        email=str(payload.email).strip().lower(),
        subject=payload.subject.strip(),
        message=payload.message.strip(),
        status="open",
        requester_fingerprint=fingerprint,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/messages", response_model=list[SupportMessageOut])
def list_support_messages(
    status_filter: str | None = Query(default=None, alias="status", pattern="^(open|in_progress|resolved|closed)$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_admin(current_user, "support:read")
    query = db.query(SupportMessage)
    if status_filter:
        query = query.filter(SupportMessage.status == status_filter)
    return query.order_by(SupportMessage.created_at.desc()).offset(offset).limit(limit).all()


@router.patch("/messages/{message_id}", response_model=SupportMessageOut)
def update_support_status(
    message_id: int,
    payload: SupportMessageStatus,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_admin(current_user, "support:manage")
    row = db.query(SupportMessage).filter(SupportMessage.id == message_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Support message not found.")
    row.status = payload.status
    audit_admin_action(db, current_user.id, "support.message.status.changed", "support_message", row.id,
                       {"status": payload.status})
    db.commit()
    db.refresh(row)
    return row
