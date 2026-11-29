from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ConversationCreate(BaseModel):
    conversation_type: Literal["customer_tailor", "order", "support"]
    recipient_id: int | None = Field(default=None, gt=0)
    order_id: int | None = Field(default=None, gt=0)
    tailoring_request_id: int | None = Field(default=None, gt=0)
    subject: str | None = Field(default=None, min_length=1, max_length=180)

    @model_validator(mode="after")
    def validate_target(self):
        if self.conversation_type == "customer_tailor" and self.recipient_id is None:
            raise ValueError("recipient_id is required for tailor conversations.")
        if self.conversation_type == "order" and (self.order_id is None) == (self.tailoring_request_id is None):
            raise ValueError("Provide exactly one marketplace order or tailoring request.")
        if self.conversation_type != "order" and (self.order_id is not None or self.tailoring_request_id is not None):
            raise ValueError("Order references are only allowed for order conversations.")
        return self


class MessageCreate(BaseModel):
    body: str | None = Field(default=None, max_length=5000)
    attachment_id: int | None = Field(default=None, gt=0)
    reply_to_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_content(self):
        if not (self.body and self.body.strip()) and self.attachment_id is None:
            raise ValueError("A message needs text or an attachment.")
        return self


class ConversationStatusUpdate(BaseModel):
    status: Literal["open", "resolved", "closed"]


class WsTicketOut(BaseModel):
    ticket: str
    expires_in_seconds: int


class ParticipantOut(BaseModel):
    user_id: int
    name: str
    phone_number: str
    role: str
    profile_photo_url: str | None = None
    online: bool


class MessageOut(BaseModel):
    id: int
    conversation_id: int
    sender_id: int
    sender_name: str
    body: str | None
    created_at: datetime
    delivered: bool
    delivered_to: list[int] = Field(default_factory=list)
    read_by: list[int]
    reply_to_id: int | None
    attachment: dict | None


class ConversationOut(BaseModel):
    id: int
    conversation_type: str
    created_by_id: int
    order_id: int | None
    tailoring_request_id: int | None
    subject: str | None
    status: str
    updated_at: datetime
    participants: list[ParticipantOut]
    last_message: MessageOut | None
    unread_count: int


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    event_type: str
    title: str
    body: str
    conversation_id: int | None
    message_id: int | None
    order_id: int | None
    tailoring_request_id: int | None
    is_read: bool
    created_at: datetime
