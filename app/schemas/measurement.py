from typing import Literal

from pydantic import BaseModel, Field


class MeasurementCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    family_member_id: int | None = Field(default=None, gt=0)
    gender: Literal["male", "female"] | None = None
    unit: Literal["cm", "in"] = "cm"
    extra_measurements: dict[str, float] = Field(default_factory=dict, max_length=20)

    chest: float | None = Field(default=None, ge=0)
    waist: float | None = Field(default=None, ge=0)
    hip: float | None = Field(default=None, ge=0)
    shoulder: float | None = Field(default=None, ge=0)
    sleeve_length: float | None = Field(default=None, ge=0)
    shirt_length: float | None = Field(default=None, ge=0)
    trouser_length: float | None = Field(default=None, ge=0)
    neck: float | None = Field(default=None, ge=0)
    inseam: float | None = Field(default=None, ge=0)
    thigh: float | None = Field(default=None, ge=0)
    wrist: float | None = Field(default=None, ge=0)
    bust: float | None = Field(default=None, ge=0)
    underbust: float | None = Field(default=None, ge=0)
    dress_length: float | None = Field(default=None, ge=0)
    skirt_length: float | None = Field(default=None, ge=0)
    arm_circumference: float | None = Field(default=None, ge=0)


class MeasurementUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    gender: Literal["male", "female"] | None = None
    unit: Literal["cm", "in"] | None = None
    extra_measurements: dict[str, float] | None = Field(default=None, max_length=20)

    chest: float | None = Field(default=None, ge=0)
    waist: float | None = Field(default=None, ge=0)
    hip: float | None = Field(default=None, ge=0)
    shoulder: float | None = Field(default=None, ge=0)
    sleeve_length: float | None = Field(default=None, ge=0)
    shirt_length: float | None = Field(default=None, ge=0)
    trouser_length: float | None = Field(default=None, ge=0)
    neck: float | None = Field(default=None, ge=0)
    inseam: float | None = Field(default=None, ge=0)
    thigh: float | None = Field(default=None, ge=0)
    wrist: float | None = Field(default=None, ge=0)
    bust: float | None = Field(default=None, ge=0)
    underbust: float | None = Field(default=None, ge=0)
    dress_length: float | None = Field(default=None, ge=0)
    skirt_length: float | None = Field(default=None, ge=0)
    arm_circumference: float | None = Field(default=None, ge=0)


class MeasurementResponse(BaseModel):
    id: int
    user_id: int
    name: str
    family_member_id: int | None = None
    gender: str | None = None
    unit: str = "cm"
    extra_measurements: dict = Field(default_factory=dict)

    chest: float | None
    waist: float | None
    hip: float | None
    shoulder: float | None
    sleeve_length: float | None
    shirt_length: float | None
    trouser_length: float | None
    neck: float | None
    inseam: float | None
    thigh: float | None
    wrist: float | None
    bust: float | None
    underbust: float | None
    dress_length: float | None
    skirt_length: float | None
    arm_circumference: float | None

    model_config = {"from_attributes": True}
