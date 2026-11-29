from pydantic import BaseModel, Field


class TailorRegistrationRequest(BaseModel):
    business_name: str = Field(
        min_length=2,
        max_length=150,
    )

    bio: str | None = Field(
        default=None,
        max_length=2000,
    )

    profile_photo_url: str | None = Field(
        default=None,
        max_length=500,
    )

    state: str = Field(
        min_length=2,
        max_length=100,
    )

    lga: str = Field(
        min_length=2,
        max_length=100,
    )

    address: str | None = Field(
        default=None,
        max_length=500,
    )

    years_of_experience: int | None = Field(
        default=None,
        ge=0,
        le=100,
    )

    specialization: str | None = Field(
        default=None,
        max_length=500,
    )


class TailorUpdateRequest(BaseModel):
    business_name: str | None = Field(
        default=None,
        min_length=2,
        max_length=150,
    )

    bio: str | None = Field(
        default=None,
        max_length=2000,
    )

    profile_photo_url: str | None = Field(
        default=None,
        max_length=500,
    )

    state: str | None = Field(
        default=None,
        max_length=100,
    )

    lga: str | None = Field(
        default=None,
        max_length=100,
    )

    address: str | None = Field(
        default=None,
        max_length=500,
    )

    years_of_experience: int | None = Field(
        default=None,
        ge=0,
        le=100,
    )

    specialization: str | None = Field(
        default=None,
        max_length=500,
    )


class TailorResponse(BaseModel):
    id: int
    user_id: int
    business_name: str
    bio: str | None
    profile_photo_url: str | None
    state: str | None
    lga: str | None
    address: str | None
    years_of_experience: int | None
    specialization: str | None
    is_active: bool
    approval_status: str = "pending"

    model_config = {"from_attributes": True}
