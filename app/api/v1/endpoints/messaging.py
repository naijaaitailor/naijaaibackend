import hashlib
import asyncio
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.admin_permissions import has_admin_permission, require_admin
from app.core.database import SessionLocal, get_db
from app.core.security import generate_secure_token, hash_token
from app.dependencies.auth import get_current_user
from app.models.marketplace import Order
from app.models.messaging import Conversation, ConversationMessage, ConversationParticipant, MessageAttachment, MessageReceipt, MessagingWsTicket, Notification
from app.models.profile import Profile
from app.models.tailor import Tailor
from app.models.tailoring_request import TailoringRequest
from app.models.tailoring_pricing import TailoringQuotation
from app.models.user import User
from app.schemas.messaging import ConversationCreate, ConversationOut, ConversationStatusUpdate, MessageCreate, MessageOut, NotificationOut, WsTicketOut
from app.services.messaging import presence_hub

router = APIRouter()
_send_times: dict[int, deque[float]] = defaultdict(deque)
_ALLOWED_FILES = {
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "application/pdf": ".pdf", "text/plain": ".txt",
    "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/mpeg": ".mp3",
    "audio/wav": ".wav", "audio/ogg": ".ogg", "audio/webm": ".webm",
    "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
}


def _valid_attachment_signature(content_type: str, contents: bytes) -> bool:
    if content_type == "image/jpeg": return contents.startswith(b"\xff\xd8\xff")
    if content_type == "image/png": return contents.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/webp": return contents[:4] == b"RIFF" and contents[8:12] == b"WEBP"
    if content_type == "application/pdf": return contents.startswith(b"%PDF-")
    if content_type == "text/plain": return b"\x00" not in contents
    if content_type in {"audio/mp4", "audio/x-m4a", "video/mp4", "video/quicktime"}:
        return len(contents) >= 12 and contents[4:8] == b"ftyp"
    if content_type == "audio/mpeg":
        return contents.startswith(b"ID3") or (len(contents) > 1 and contents[0] == 0xFF and contents[1] & 0xE0 == 0xE0)
    if content_type == "audio/wav": return len(contents) >= 12 and contents[:4] == b"RIFF" and contents[8:12] == b"WAVE"
    if content_type in {"audio/ogg", "audio/webm"}: return contents.startswith(b"OggS") or contents.startswith(bytes.fromhex("1a45dfa3"))
    if content_type in {"video/webm"}: return contents.startswith(bytes.fromhex("1a45dfa3"))
    return False


def _ensure_access(db: Session, conversation_id: int, user: User) -> Conversation:
    conversation = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    is_participant = db.query(ConversationParticipant.id).filter_by(conversation_id=conversation_id, user_id=user.id).first() is not None
    if user.is_admin and conversation.conversation_type == "support":
        require_admin(user, "support:read")
        return conversation
    if is_participant:
        return conversation
    raise HTTPException(status_code=403, detail="You are not a participant in this conversation.")


def _participants(db: Session, conversation_id: int) -> list[int]:
    return [row[0] for row in db.query(ConversationParticipant.user_id).filter_by(conversation_id=conversation_id).all()]


def _check_send_rate(user_id: int):
    now = time.monotonic()
    recent = _send_times[user_id]
    while recent and now - recent[0] > 60:
        recent.popleft()
    if len(recent) >= settings.MESSAGE_RATE_LIMIT_PER_MINUTE:
        raise HTTPException(status_code=429, detail="You are sending messages too quickly.")
    recent.append(now)


def _public_name(user: User) -> str:
    if user.profile and user.profile.full_name:
        return user.profile.full_name
    if user.tailor and user.tailor.business_name:
        return user.tailor.business_name
    return "Administrator" if user.is_admin else user.phone_number


def _message_out(db: Session, message: ConversationMessage) -> dict:
    sender = db.query(User).options(joinedload(User.profile), joinedload(User.tailor)).filter(User.id == message.sender_id).first()
    receipts = db.query(MessageReceipt).filter(MessageReceipt.message_id == message.id).all()
    attachment = None
    if message.attachment_id:
        file = db.query(MessageAttachment).filter(MessageAttachment.id == message.attachment_id).first()
        if file:
            attachment = {"id": file.id, "name": file.original_name, "content_type": file.content_type, "size_bytes": file.size_bytes, "duration_ms": file.duration_ms, "url": f"/api/v1/messaging/attachments/{file.id}"}
    return {
        "id": message.id, "conversation_id": message.conversation_id, "sender_id": message.sender_id,
        "sender_name": _public_name(sender) if sender else "Account", "body": message.body,
        "created_at": message.created_at, "delivered": bool(receipts) and all(r.delivered_at for r in receipts),
        "delivered_to": [r.user_id for r in receipts if r.delivered_at],
        "read_by": [r.user_id for r in receipts if r.read_at], "reply_to_id": message.reply_to_id,
        "attachment": attachment,
    }


def _store_message(db: Session, conversation: Conversation, user: User, payload: MessageCreate) -> ConversationMessage:
    if user.is_admin and conversation.conversation_type == "support":
        require_admin(user, "support:manage")
    text = payload.body.strip() if payload.body else None
    attachment = None
    if payload.attachment_id:
        attachment = db.query(MessageAttachment).filter(
            MessageAttachment.id == payload.attachment_id,
            MessageAttachment.conversation_id == conversation.id,
            MessageAttachment.uploaded_by_id == user.id,
        ).first()
        if attachment is None:
            raise HTTPException(status_code=404, detail="Attachment not found or does not belong to you.")
    if payload.reply_to_id and not db.query(ConversationMessage.id).filter(
        ConversationMessage.id == payload.reply_to_id,
        ConversationMessage.conversation_id == conversation.id,
    ).first():
        raise HTTPException(status_code=404, detail="Referenced message not found in this conversation.")
    _check_send_rate(user.id)
    row = ConversationMessage(conversation_id=conversation.id, sender_id=user.id, body=text,
                              attachment_id=attachment.id if attachment else None,
                              reply_to_id=payload.reply_to_id)
    db.add(row)
    conversation.updated_at = datetime.now(timezone.utc)
    if conversation.status in {"resolved", "closed"} and not user.is_admin:
        conversation.status = "open"
    db.flush()
    recipient_ids = [uid for uid in _participants(db, conversation.id) if uid != user.id]
    if conversation.conversation_type == "support":
        admins = db.query(User).filter(User.is_admin.is_(True), User.is_active.is_(True), User.id != user.id).all()
        recipient_ids.extend(admin.id for admin in admins if has_admin_permission(admin, "support:read"))
    for recipient_id in set(recipient_ids):
        db.add(MessageReceipt(message_id=row.id, user_id=recipient_id))
        preview = text[:160] if text else "Sent an attachment"
        db.add(Notification(user_id=recipient_id, event_type="new_message", title="New message", body=preview,
                            conversation_id=conversation.id, message_id=row.id, order_id=conversation.order_id))
    db.commit()
    db.refresh(row)
    return row


async def _deliver(db: Session, message: ConversationMessage, actor_id: int):
    event = {"type": "message", "message": _message_out(db, message)}
    recipient_ids = [uid for uid in _participants(db, message.conversation_id) if uid != actor_id]
    conversation = db.query(Conversation).filter_by(id=message.conversation_id).first()
    if conversation and conversation.conversation_type == "support":
        admins = db.query(User).filter(User.is_admin.is_(True), User.is_active.is_(True), User.id != actor_id).all()
        recipient_ids.extend(admin.id for admin in admins if has_admin_permission(admin, "support:read"))
    delivered = await presence_hub.broadcast(recipient_ids, event)
    if delivered:
        db.query(MessageReceipt).filter(MessageReceipt.message_id == message.id, MessageReceipt.user_id.in_(delivered)).update(
            {MessageReceipt.delivered_at: datetime.now(timezone.utc)}, synchronize_session=False)
        db.commit()
        await presence_hub.broadcast([actor_id], {"type": "delivery_receipt", "message_id": message.id, "delivered_to": delivered})


def _mark_read(db: Session, conversation: Conversation, user: User, up_to_message_id: int | None = None) -> int:
    now = datetime.now(timezone.utc)
    query = db.query(MessageReceipt).join(ConversationMessage, ConversationMessage.id == MessageReceipt.message_id).filter(
        ConversationMessage.conversation_id == conversation.id, MessageReceipt.user_id == user.id, MessageReceipt.read_at.is_(None))
    if up_to_message_id:
        query = query.filter(MessageReceipt.message_id <= up_to_message_id)
    rows = query.all()
    for row in rows:
        row.read_at = now
        if row.delivered_at is None:
            row.delivered_at = now
    participant = db.query(ConversationParticipant).filter_by(conversation_id=conversation.id, user_id=user.id).first()
    if participant is None and user.is_admin and conversation.conversation_type == "support":
        participant = ConversationParticipant(conversation_id=conversation.id, user_id=user.id)
        db.add(participant)
        db.flush()
    latest = db.query(func.max(ConversationMessage.id)).filter(ConversationMessage.conversation_id == conversation.id).scalar()
    if participant and latest:
        participant.last_read_message_id = min(latest, up_to_message_id) if up_to_message_id else latest
        participant.last_read_at = now
    db.commit()
    return len(rows)


def _conversation_base(db: Session, conversation: Conversation, user_id: int) -> dict:
    participants = db.query(ConversationParticipant).options(joinedload(ConversationParticipant.user).joinedload(User.profile), joinedload(ConversationParticipant.user).joinedload(User.tailor)).filter_by(conversation_id=conversation.id).all()
    last = db.query(ConversationMessage).filter_by(conversation_id=conversation.id).order_by(ConversationMessage.id.desc()).first()
    unread = db.query(MessageReceipt.id).join(ConversationMessage, ConversationMessage.id == MessageReceipt.message_id).filter(
        ConversationMessage.conversation_id == conversation.id, MessageReceipt.user_id == user_id, MessageReceipt.read_at.is_(None)).count()
    return {
        "id": conversation.id, "conversation_type": conversation.conversation_type,
        "created_by_id": conversation.created_by_id, "order_id": conversation.order_id,
        "tailoring_request_id": conversation.tailoring_request_id,
        "subject": conversation.subject, "status": conversation.status, "updated_at": conversation.updated_at,
        "participants": [{"user_id": p.user_id, "name": _public_name(p.user), "phone_number": p.user.phone_number,
                          "role": "admin" if p.user.is_admin else "tailor" if p.user.role_tailor else "customer",
                          "profile_photo_url": p.user.profile.profile_photo_url if p.user.profile else (p.user.tailor.profile_photo_url if p.user.tailor else None),
                          "online": False} for p in participants],
        "last_message": _message_out(db, last) if last else None, "unread_count": unread,
    }


@router.post("/ws-ticket", response_model=WsTicketOut)
def issue_ws_ticket(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    raw = generate_secure_token()
    db.query(MessagingWsTicket).filter(MessagingWsTicket.expires_at < datetime.now(timezone.utc)).delete(synchronize_session=False)
    db.add(MessagingWsTicket(user_id=user.id, token_hash=hash_token(raw), expires_at=datetime.now(timezone.utc) + timedelta(seconds=settings.WS_TICKET_TTL_SECONDS)))
    db.commit()
    return {"ticket": raw, "expires_in_seconds": settings.WS_TICKET_TTL_SECONDS}


@router.post("/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(payload: ConversationCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    participant_ids = [user.id]
    order = None
    tailoring_request = None
    if payload.conversation_type == "customer_tailor":
        if not user.role_customer or user.is_admin:
            raise HTTPException(status_code=403, detail="Only customers can start a tailor conversation.")
        tailor = db.query(User).filter(User.id == payload.recipient_id, User.role_tailor.is_(True), User.is_active.is_(True)).first()
        if not tailor:
            raise HTTPException(status_code=404, detail="Active tailor not found.")
        if not db.query(Tailor.id).filter(Tailor.user_id == tailor.id, Tailor.is_active.is_(True)).first():
            raise HTTPException(status_code=404, detail="Active tailor profile not found.")
        participant_ids.append(tailor.id)
    elif payload.conversation_type == "order":
        if payload.order_id:
            order = db.query(Order).filter(Order.id == payload.order_id).first()
            if not order or user.id not in (order.customer_id, order.seller_id):
                raise HTTPException(status_code=404, detail="Order not found or not accessible.")
            participant_ids = [order.customer_id, order.seller_id]
        else:
            tailoring_request = db.query(TailoringRequest).filter(TailoringRequest.id == payload.tailoring_request_id).first()
            tailor_profile = db.query(Tailor).filter(Tailor.id == tailoring_request.tailor_id).first() if tailoring_request else None
            if not tailoring_request or not tailor_profile or user.id not in (tailoring_request.customer_id, tailor_profile.user_id):
                raise HTTPException(status_code=404, detail="Tailoring request not found or not accessible.")
            participant_ids = [tailoring_request.customer_id, tailor_profile.user_id]
    elif user.is_admin:
        raise HTTPException(status_code=400, detail="Administrators reply to support conversations instead of opening one.")

    if payload.conversation_type == "support":
        existing = db.query(Conversation).join(ConversationParticipant).filter(
            Conversation.conversation_type == "support", Conversation.status == "open",
            ConversationParticipant.user_id == user.id).first()
        if existing:
            return _conversation_base(db, existing, user.id)
    if order:
        existing = db.query(Conversation).filter(Conversation.conversation_type == "order", Conversation.order_id == order.id).first()
        if existing:
            return _conversation_base(db, existing, user.id)
    if tailoring_request:
        existing = db.query(Conversation).filter(Conversation.conversation_type == "order", Conversation.tailoring_request_id == tailoring_request.id).first()
        if existing:
            return _conversation_base(db, existing, user.id)
    conversation = Conversation(conversation_type=payload.conversation_type, created_by_id=user.id,
                                order_id=order.id if order else None,
                                tailoring_request_id=tailoring_request.id if tailoring_request else None,
                                subject=payload.subject.strip() if payload.subject else None)
    db.add(conversation)
    db.flush()
    for uid in set(participant_ids):
        db.add(ConversationParticipant(conversation_id=conversation.id, user_id=uid))
    db.commit()
    db.refresh(conversation)
    return _conversation_base(db, conversation, user.id)


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(q: str | None = Query(default=None, max_length=100), offset: int = Query(default=0, ge=0), limit: int = Query(default=30, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.is_admin:
        require_admin(user, "support:read")
    membership = db.query(ConversationParticipant.id).filter(ConversationParticipant.conversation_id == Conversation.id, ConversationParticipant.user_id == user.id).exists()
    query = db.query(Conversation).filter(or_(membership, Conversation.conversation_type == "support") if user.is_admin else membership)
    if q:
        query = query.filter(or_(Conversation.subject.ilike(f"%{q}%"), Conversation.id.in_(db.query(ConversationMessage.conversation_id).filter(ConversationMessage.body.ilike(f"%{q}%")))))
    rows = query.order_by(Conversation.updated_at.desc()).offset(offset).limit(limit).all()
    result = []
    for row in rows:
        item = _conversation_base(db, row, user.id)
        for participant in item["participants"]:
            participant["online"] = await presence_hub.online(participant["user_id"])
        result.append(item)
    return result


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _ensure_access(db, conversation_id, user)
    item = _conversation_base(db, row, user.id)
    for participant in item["participants"]:
        participant["online"] = await presence_hub.online(participant["user_id"])
    return item


@router.get("/conversations/{conversation_id}/order-assistant")
def order_assistant_status(conversation_id: int, language: str = Query(default="en", pattern="^(en|ha)$"), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Provide verified status facts to participants without inventing missing data."""
    conversation = _ensure_access(db, conversation_id, user)
    if conversation.conversation_type != "order":
        raise HTTPException(status_code=409, detail="This assistant is available inside order conversations.")
    if conversation.order_id is not None:
        order = db.query(Order).filter_by(id=conversation.order_id).first()
        if order is None:
            raise HTTPException(status_code=404, detail="The linked order is no longer available.")
        result = {
            "source": "marketplace_order", "order_number": order.order_number,
            "status": order.status, "payment_status": order.payment_status,
            "payment_amount_kobo": int(order.total * 100) if order.payment_status == "success" else None,
            "delivery_address": order.delivery_address,
            "estimated_completion_at": None,
            "quotation_amount_kobo": None, "quotation_status": None,
            "measurement_status": "not_applicable", "progress_stage": order.status,
            "delivery_status": order.status,
            "pending_actions": (["seller confirmation"] if order.status == "pending" else []),
            "missing_information": ["estimated completion date is not recorded"],
            "human_support_available": True,
        }
        result["summary"] = _order_assistant_summary(result, language)
        return result
    tailoring_request = db.query(TailoringRequest).filter_by(id=conversation.tailoring_request_id).first()
    if tailoring_request is None:
        raise HTTPException(status_code=404, detail="The linked tailoring request is no longer available.")
    quote = db.query(TailoringQuotation).filter_by(tailoring_request_id=tailoring_request.id).order_by(TailoringQuotation.version.desc()).first()
    pending_actions = []
    if not quote or quote.status == "pending": pending_actions.append("customer quotation response")
    if tailoring_request.payment_status != "success" and quote and quote.status == "accepted": pending_actions.append("payment")
    if tailoring_request.payment_status == "success" and not tailoring_request.measurement_id: pending_actions.append("measurements")
    if tailoring_request.progress_stage in {"ready_for_collection", "ready_for_delivery"}: pending_actions.append("customer completion confirmation")
    result = {
        "source": "tailoring_request", "order_number": tailoring_request.request_number,
        "status": tailoring_request.status, "payment_status": tailoring_request.payment_status,
        "payment_amount_kobo": tailoring_request.payment_amount_kobo,
        "quotation_status": quote.status if quote else "pending",
        "quotation_amount_kobo": quote.amount_kobo if quote else None,
        "measurement_status": "provided" if tailoring_request.measurement_id else "pending",
        "delivery_address": tailoring_request.delivery_address,
        "delivery_status": "ready" if tailoring_request.progress_stage in {"ready_for_collection", "ready_for_delivery"} else "in_progress" if tailoring_request.progress_stage else "not_started",
        "progress_stage": tailoring_request.progress_stage or tailoring_request.status,
        "estimated_completion_at": tailoring_request.estimated_completion_at,
        "pending_actions": pending_actions,
        "missing_information": [] if tailoring_request.estimated_completion_at else ["estimated completion date is not recorded"],
        "human_support_available": True,
    }
    result["summary"] = _order_assistant_summary(result, language)
    return result


class OrderAssistantQuestion(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    language: str = Field(default="en", pattern="^(en|ha)$")


def _order_assistant_summary(facts: dict, language: str) -> str:
    status = str(facts.get("progress_stage") or facts.get("status") or "unknown").replace("_", " ")
    payment = facts.get("payment_status", "unknown")
    eta = facts.get("estimated_completion_at")
    eta_text = f" Estimated completion: {eta.isoformat() if hasattr(eta, 'isoformat') else eta}." if eta else ""
    quote = facts.get("quotation_amount_kobo")
    quote_text = f" Accepted quotation: NGN {quote / 100:.2f}." if quote is not None else ""
    if language == "ha":
        return f"Oda {facts['order_number']} tana mataki: {status}. Matsayin biya: {payment}.{quote_text}{eta_text} " + ("Akwai matakan da suke jiran ku." if facts.get("pending_actions") else "Babu wani mataki da yake jiran ku a yanzu.")
    return f"Order {facts['order_number']} is at {status}. Payment status: {payment}.{quote_text}{eta_text} " + ("There are pending actions." if facts.get("pending_actions") else "There are no pending actions right now.")


@router.post("/conversations/{conversation_id}/order-assistant")
def ask_order_assistant(conversation_id: int, payload: OrderAssistantQuestion, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # This deterministic tool-backed answer reads only the linked, authorized
    # order. No model receives unrestricted database access or can mutate it.
    facts = order_assistant_status(conversation_id, payload.language, db, user)
    facts["question"] = payload.question
    facts["answer"] = facts["summary"]
    facts["provider"] = "deterministic_fallback"
    return facts


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
def update_conversation(conversation_id: int, payload: ConversationStatusUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _ensure_access(db, conversation_id, user)
    if user.is_admin and row.conversation_type == "support":
        require_admin(user, "support:manage")
    elif not user.is_admin and (row.conversation_type != "support" or row.created_by_id != user.id):
        raise HTTPException(status_code=403, detail="Only support owners or administrators can change this status.")
    row.status = payload.status
    row.updated_at = datetime.now(timezone.utc)
    if payload.status in {"resolved", "closed"}:
        for uid in _participants(db, row.id):
            if uid != user.id:
                db.add(Notification(user_id=uid, event_type="support_resolved", title="Support conversation updated", body=f"Your conversation is {payload.status}.", conversation_id=row.id))
    db.commit()
    return _conversation_base(db, row, user.id)


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def get_messages(conversation_id: int, before_id: int | None = Query(default=None, gt=0), limit: int = Query(default=40, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _ensure_access(db, conversation_id, user)
    query = db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conversation_id)
    if before_id:
        query = query.filter(ConversationMessage.id < before_id)
    rows = query.order_by(ConversationMessage.id.desc()).limit(limit).all()
    return [_message_out(db, row) for row in reversed(rows)]


@router.post("/conversations/{conversation_id}/messages", response_model=MessageOut, status_code=201)
async def send_message(conversation_id: int, payload: MessageCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = _ensure_access(db, conversation_id, user)
    row = _store_message(db, conversation, user, payload)
    await _deliver(db, row, user.id)
    return _message_out(db, row)


@router.post("/conversations/{conversation_id}/read")
async def mark_read(conversation_id: int, up_to_message_id: int | None = Query(default=None, gt=0), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = _ensure_access(db, conversation_id, user)
    count = _mark_read(db, conversation, user, up_to_message_id)
    await presence_hub.broadcast([uid for uid in _participants(db, conversation_id) if uid != user.id], {"type": "read_receipt", "conversation_id": conversation_id, "user_id": user.id, "up_to_message_id": up_to_message_id})
    return {"marked_read": count}


@router.post("/conversations/{conversation_id}/attachments", status_code=201)
async def upload_attachment(conversation_id: int, file: UploadFile = File(...), duration_ms: int | None = Query(default=None, ge=0, le=600_000), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _ensure_access(db, conversation_id, user)
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    extension = _ALLOWED_FILES.get(content_type)
    if not extension:
        raise HTTPException(status_code=415, detail="This image, audio, video or document format is not supported.")
    max_bytes = settings.MESSAGE_VIDEO_MAX_BYTES if content_type.startswith("video/") else settings.MESSAGE_AUDIO_MAX_BYTES if content_type.startswith("audio/") else settings.MESSAGE_ATTACHMENT_MAX_BYTES
    contents = await file.read(max_bytes + 1)
    if not contents or len(contents) > max_bytes:
        raise HTTPException(status_code=413, detail="Attachment is empty or exceeds the configured size limit.")
    if not _valid_attachment_signature(content_type, contents):
        raise HTTPException(status_code=415, detail="The file content does not match its declared type.")
    safe_name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(file.filename or "attachment").name)[:255] or "attachment"
    storage_key = f"{uuid.uuid4().hex}{extension}"
    directory = settings.PRIVATE_MESSAGE_STORAGE_DIR.resolve()
    public_media = settings.PUBLIC_MEDIA_STORAGE_DIR.resolve()
    if directory == public_media or public_media in directory.parents:
        raise HTTPException(status_code=500, detail="Private attachment storage must be outside the public media directory.")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / storage_key
    path.write_bytes(contents)
    row = MessageAttachment(conversation_id=conversation_id, uploaded_by_id=user.id, storage_key=storage_key,
                            original_name=safe_name, content_type=content_type, size_bytes=len(contents), duration_ms=duration_ms)
    try:
        db.add(row)
        db.commit()
        db.refresh(row)
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return {"id": row.id, "name": row.original_name, "content_type": row.content_type, "size_bytes": row.size_bytes, "duration_ms": row.duration_ms}


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    attachment = db.query(MessageAttachment).filter_by(id=attachment_id).first()
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found.")
    _ensure_access(db, attachment.conversation_id, user)
    directory = settings.PRIVATE_MESSAGE_STORAGE_DIR.resolve()
    path = (directory / attachment.storage_key).resolve()
    if path.parent != directory or not path.is_file():
        raise HTTPException(status_code=404, detail="Attachment file not found.")
    return FileResponse(path, media_type=attachment.content_type, filename=attachment.original_name, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(unread_only: bool = False, offset: int = Query(default=0, ge=0), limit: int = Query(default=40, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = db.query(Notification).filter(Notification.user_id == user.id)
    if unread_only:
        query = query.filter(Notification.is_read.is_(False))
    return query.order_by(Notification.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/notifications/unread-count")
def unread_notification_count(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"count": db.query(Notification.id).filter(Notification.user_id == user.id, Notification.is_read.is_(False)).count()}


@router.post("/notifications/{notification_id}/read", status_code=204)
def read_notification(notification_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(Notification).filter_by(id=notification_id, user_id=user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Notification not found.")
    row.is_read = True
    db.commit()


@router.post("/notifications/read-all")
def read_all_notifications(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    count = db.query(Notification).filter(Notification.user_id == user.id, Notification.is_read.is_(False)).update({Notification.is_read: True}, synchronize_session=False)
    db.commit()
    return {"marked_read": count}


def _peer_ids(db: Session, user_id: int) -> list[int]:
    user_conversations = db.query(ConversationParticipant.conversation_id).filter_by(user_id=user_id)
    rows = db.query(ConversationParticipant.user_id).filter(
        ConversationParticipant.conversation_id.in_(user_conversations),
        ConversationParticipant.user_id != user_id).distinct().all()
    return [row[0] for row in rows]


@router.websocket("/ws")
async def messaging_socket(socket: WebSocket):
    await socket.accept()
    db: Session = SessionLocal()
    user_id = None
    try:
        try:
            auth_frame = await asyncio.wait_for(socket.receive_json(), timeout=10)
        except Exception:
            await socket.close(code=4401, reason="Authentication required")
            return
        ticket = auth_frame.get("ticket") if isinstance(auth_frame, dict) and auth_frame.get("type") == "auth" else None
        if not isinstance(ticket, str) or len(ticket) > 200:
            await socket.close(code=4401, reason="Invalid authentication")
            return
        ticket_row = db.query(MessagingWsTicket).filter_by(token_hash=hash_token(ticket)).with_for_update().first()
        expires_at = ticket_row.expires_at if ticket_row and ticket_row.expires_at.tzinfo else (ticket_row.expires_at.replace(tzinfo=timezone.utc) if ticket_row else None)
        if not ticket_row or expires_at <= datetime.now(timezone.utc):
            if ticket_row:
                db.delete(ticket_row)
                db.commit()
            await socket.close(code=4401, reason="Ticket expired or already used")
            return
        user = db.query(User).filter_by(id=ticket_row.user_id, is_active=True).first()
        user_id = user.id if user else None
        db.delete(ticket_row)
        db.commit()
        if user_id is None:
            await socket.close(code=4401, reason="Account unavailable")
            return
        first = await presence_hub.connect(user_id, socket)
        await socket.send_json({"type": "connected", "user_id": user_id})
        if first:
            await presence_hub.broadcast(_peer_ids(db, user_id), {"type": "presence", "user_id": user_id, "online": True})
        while True:
            data = await socket.receive_json()
            if not isinstance(data, dict):
                await socket.send_json({"type": "error", "detail": "Invalid event."})
                continue
            kind = data.get("type")
            if kind == "ping":
                await socket.send_json({"type": "pong"})
                continue
            if kind not in {"message", "typing", "read"}:
                await socket.send_json({"type": "error", "detail": "Unsupported event."})
                continue
            conversation_id = data.get("conversation_id")
            if not isinstance(conversation_id, int):
                await socket.send_json({"type": "error", "detail": "A valid conversation_id is required."})
                continue
            try:
                conversation = _ensure_access(db, conversation_id, user)
                if kind == "typing":
                    await presence_hub.broadcast([uid for uid in _participants(db, conversation_id) if uid != user_id], {"type": "typing", "conversation_id": conversation_id, "user_id": user_id, "is_typing": bool(data.get("is_typing", True))})
                elif kind == "read":
                    count = _mark_read(db, conversation, user, data.get("up_to_message_id"))
                    await presence_hub.broadcast([uid for uid in _participants(db, conversation_id) if uid != user_id], {"type": "read_receipt", "conversation_id": conversation_id, "user_id": user_id, "up_to_message_id": data.get("up_to_message_id"), "marked_read": count})
                else:
                    payload = MessageCreate(body=data.get("body"), attachment_id=data.get("attachment_id"), reply_to_id=data.get("reply_to_id"))
                    message = _store_message(db, conversation, user, payload)
                    await _deliver(db, message, user_id)
            except HTTPException as exc:
                db.rollback()
                await socket.send_json({"type": "error", "status": exc.status_code, "detail": exc.detail})
            except Exception:
                db.rollback()
                await socket.send_json({"type": "error", "detail": "Message could not be processed."})
    except WebSocketDisconnect:
        pass
    finally:
        if user_id is not None:
            last = await presence_hub.disconnect(user_id, socket)
            if last:
                await presence_hub.broadcast(_peer_ids(db, user_id), {"type": "presence", "user_id": user_id, "online": False})
        db.close()
