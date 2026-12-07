from pydantic import BaseModel, Field


class RefundRequestIn(BaseModel):
    amount_kobo: int = Field(gt=0, le=100_000_000_000)
    idempotency_key: str = Field(min_length=8, max_length=160)
    reason: str = Field(min_length=3, max_length=1000)


class RefundRejectionIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
