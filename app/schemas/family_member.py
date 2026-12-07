from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict


class FamilyMemberCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    gender: Literal["male", "female"]
    age_group: Literal["child", "teen", "adult", "mature_adult"]
    preferences: dict[str, str] = Field(default_factory=dict, max_length=30)


class FamilyMemberUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    gender: Literal["male", "female"] | None = None
    age_group: Literal["child", "teen", "adult", "mature_adult"] | None = None
    preferences: dict[str, str] | None = Field(default=None, max_length=30)


class FamilyMemberOut(BaseModel):
    id: int
    user_id: int
    name: str
    gender: str
    age_group: str
    preferences: dict[str, str]
    profile_photo_url: str | None = None
    created_at: datetime
    archived_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
