import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _NeedsAName(BaseModel):
    name_ar: str | None = None
    name_en: str | None = None

    @model_validator(mode="after")
    def _check_name(self):
        if not (self.name_ar or self.name_en):
            raise ValueError("name_ar or name_en is required")
        return self


class CategoryCreate(_NeedsAName):
    slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9-]+$")
    parent_id: uuid.UUID | None = None


class CategoryOut(CategoryCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    created_at: datetime


class ProductCreate(_NeedsAName):
    sku: str = Field(min_length=1, max_length=64)
    description_ar: str | None = None
    description_en: str | None = None
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=3)
    currency: str = Field(default="JOD", min_length=3, max_length=3)
    category_id: uuid.UUID | None = None
    attributes: dict = Field(default_factory=dict)


class ProductUpdate(BaseModel):
    """PATCH body. Every field is optional; apply it with model_dump(exclude_unset=True).

    The "needs a name" rule is checked in the route, against the stored row, because a body that
    nulls only one name is fine or not depending on what the product already has.
    """
    sku: str | None = Field(default=None, min_length=1, max_length=64)
    name_ar: str | None = None
    name_en: str | None = None
    description_ar: str | None = None
    description_en: str | None = None
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=3)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    category_id: uuid.UUID | None = None
    attributes: dict | None = None
    is_active: bool | None = None  # false hides the product from search; GET and list still show it

    @model_validator(mode="after")
    def _no_null_for_required_columns(self):
        for field in ("sku", "price", "currency", "attributes", "is_active"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ProductOut(ProductCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    is_active: bool
    created_at: datetime


class SearchHit(BaseModel):
    id: uuid.UUID
    sku: str
    name_ar: str | None
    name_en: str | None
    price: Decimal
    rank: float
