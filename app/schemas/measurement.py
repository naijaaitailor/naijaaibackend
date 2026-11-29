from pydantic import BaseModel, Field


class MeasurementCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    chest: float | None = Field(default=None, ge=0)
    waist: float | None = Field(default=None, ge=0)
    hip: float | None = Field(default=None, ge=0)
    shoulder: float | None = Field(default=None, ge=0)
    sleeve_length: float | None = Field(default=None, ge=0)
    shirt_length: float | None = Field(default=None, ge=0)
    trouser_length: float | None = Field(default=None, ge=0)
    neck: float | None = Field(default=None, ge=0)


class MeasurementUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)

    chest: float | None = Field(default=None, ge=0)
    waist: float | None = Field(default=None, ge=0)
    hip: float | None = Field(default=None, ge=0)
    shoulder: float | None = Field(default=None, ge=0)
    sleeve_length: float | None = Field(default=None, ge=0)
    shirt_length: float | None = Field(default=None, ge=0)
    trouser_length: float | None = Field(default=None, ge=0)
    neck: float | None = Field(default=None, ge=0)


class MeasurementResponse(BaseModel):
    id: int
    user_id: int
    name: str

    chest: float | None
    waist: float | None
    hip: float | None
    shoulder: float | None
    sleeve_length: float | None
    shirt_length: float | None
    trouser_length: float | None
    neck: float | None

    model_config = {"from_attributes": True}