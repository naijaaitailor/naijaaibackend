from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime

class OrderLineIn(BaseModel):
    product_id: int
    variant_id: int | None = None
    quantity: int = Field(ge=1, le=100)

class OrderCreate(BaseModel):
    seller_id: int
    items: list[OrderLineIn] = Field(min_length=1, max_length=50)
    delivery_address: str = Field(min_length=5, max_length=2000)
    delivery_fee: float = Field(default=0, ge=0)
    measurement_id: int | None = None
    customer_note: str | None = Field(default=None, max_length=2000)
    payment_method: str = Field(default="manual", pattern="^(manual|cash_on_delivery)$")

class StatusUpdate(BaseModel):
    status: str = Field(pattern="^(accepted|declined|processing|ready|shipped|delivered|cancelled)$")
    note: str | None = Field(default=None, max_length=1000)

class OrderItemOut(BaseModel):
    id: int
    product_id: int | None
    variant_id: int | None = None
    product_name: str
    unit_price: float
    quantity: int
    model_config = ConfigDict(from_attributes=True)

class OrderEventOut(BaseModel):
    status: str
    note: str | None = None
    created_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)

class OrderOut(BaseModel):
    id: int
    order_number: str
    customer_id: int
    seller_id: int
    status: str
    subtotal: float
    delivery_fee: float
    total: float
    currency: str
    delivery_address: str
    customer_note: str | None
    payment_method: str
    payment_status: str
    created_at: datetime
    items: list[OrderItemOut]
    events: list[OrderEventOut] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)
