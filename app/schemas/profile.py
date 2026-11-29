from pydantic import BaseModel, Field


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=150)
    profile_photo_url: str | None = Field(default=None, max_length=500)


class AddressUpdateRequest(BaseModel):
    nationality: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    lga: str | None = Field(default=None, max_length=100)
    ward: str | None = Field(default=None, max_length=100)
    street_1: str | None = Field(default=None, max_length=255)
    street_2: str | None = Field(default=None, max_length=255)


class ProfileResponse(BaseModel):
    id: int
    user_id: int
    full_name: str | None
    profile_photo_url: str | None

    model_config = {"from_attributes": True}


class AddressResponse(BaseModel):
    id: int
    user_id: int
    nationality: str | None
    state: str | None
    lga: str | None
    ward: str | None
    street_1: str | None
    street_2: str | None

    model_config = {"from_attributes": True}


class UserProfileResponse(BaseModel):
    id: int
    phone_number: str
    is_active: bool
    is_phone_verified: bool
    role_customer: bool
    role_tailor: bool
    profile: ProfileResponse | None
    address: AddressResponse | None

    model_config = {"from_attributes": True}
