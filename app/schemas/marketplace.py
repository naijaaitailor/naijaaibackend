from pydantic import BaseModel, Field, ConfigDict, HttpUrl, field_validator

class CategoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    slug: str = Field(min_length=2, max_length=120, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str = Field(min_length=10, max_length=3000)

class CategoryOut(CategoryCreate):
    id: int
    is_active: bool
    model_config = ConfigDict(from_attributes=True)

class ProductCreate(BaseModel):
    category_id: int
    name: str = Field(min_length=2, max_length=180)
    description: str | None = None
    price: float = Field(gt=0)
    stock_quantity: int = Field(ge=0)
    condition: str = Field(default="new", pattern="^(new|used)$")
    currency: str = Field(default="NGN", min_length=3, max_length=3)

    @field_validator("description")
    @classmethod
    def nonblank_description(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Provide at least 10 characters describing the product.")
        return value

class ProductUpdate(BaseModel):
    category_id: int | None = None
    name: str | None = Field(default=None, min_length=2, max_length=180)
    description: str | None = None
    price: float | None = Field(default=None, gt=0)
    stock_quantity: int | None = Field(default=None, ge=0)
    condition: str | None = Field(default=None, pattern="^(new|used)$")
    is_active: bool | None = None

class ImageCreate(BaseModel):
    image_url: HttpUrl
    alt_text: str | None = Field(default=None, max_length=250)
    position: int = Field(default=0, ge=0)
    is_primary: bool = False

class ImageOut(BaseModel):
    id: int
    image_url: str
    alt_text: str | None
    position: int
    is_primary: bool
    model_config = ConfigDict(from_attributes=True)

class ProductOut(BaseModel):
    id: int
    seller_id: int
    category_id: int
    name: str
    slug: str
    description: str | None
    price: float
    currency: str
    stock_quantity: int
    condition: str
    is_active: bool
    images: list[ImageOut]
    model_config = ConfigDict(from_attributes=True)
