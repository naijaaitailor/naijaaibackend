from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class AIDesignOut(BaseModel):
    id: int
    image_url: str
    fabric_image_url: str | None = None
    style_reference_image_url: str | None = None
    style: str
    occasion: str
    notes: str | None
    model: str
    is_saved: bool
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class AIDesignUpdate(BaseModel):
    is_saved: bool


class SupportMessageCreate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    email: EmailStr
    subject: str = Field(min_length=3, max_length=180)
    message: str = Field(min_length=10, max_length=5000)


class SupportMessageOut(BaseModel):
    id: int
    name: str
    email: EmailStr
    subject: str
    message: str
    status: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SupportMessageStatus(BaseModel):
    status: str = Field(pattern="^(open|in_progress|resolved|closed)$")


class SubscriptionPlanCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=140, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=3000)
    price_kobo: int = Field(ge=0, le=1_000_000_000)
    billing_interval: str = Field(pattern="^(monthly|yearly|one_time)$")
    duration_days: int = Field(ge=1, le=3660)
    features: list[str] = Field(default_factory=list, max_length=30)


class SubscriptionPlanOut(SubscriptionPlanCreate):
    id: int
    currency: str
    is_active: bool
    model_config = ConfigDict(from_attributes=True)


class SubscriptionPurchase(BaseModel):
    plan_id: int
    email: EmailStr | None = None


class SubscriptionOut(BaseModel):
    id: int
    plan_id: int
    reference: str
    status: str
    amount_kobo: int
    currency: str
    checkout_url: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)
