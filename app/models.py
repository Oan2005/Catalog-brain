"""ORM models. Only what week 1 needs; add Order/OrderItem/Variant yourself (see README)."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CHAR, Boolean, DateTime, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_UUID_PK = {"primary_key": True, "server_default": text("gen_random_uuid()")}
_NOW = {"server_default": text("now()")}


class Base(DeclarativeBase):
    pass


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(**_UUID_PK)
    tenant_id: Mapped[uuid.UUID]
    key_hash: Mapped[str] = mapped_column(Text)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[uuid.UUID] = mapped_column(**_UUID_PK)
    tenant_id: Mapped[uuid.UUID]
    parent_id: Mapped[uuid.UUID | None]
    slug: Mapped[str] = mapped_column(Text)
    name_ar: Mapped[str | None] = mapped_column(Text)
    name_en: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), **_NOW)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(**_UUID_PK)
    tenant_id: Mapped[uuid.UUID]
    category_id: Mapped[uuid.UUID | None]
    sku: Mapped[str] = mapped_column(Text)
    name_ar: Mapped[str | None] = mapped_column(Text)
    name_en: Mapped[str | None] = mapped_column(Text)
    description_ar: Mapped[str | None] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    currency: Mapped[str] = mapped_column(CHAR(3), server_default="JOD")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    attributes: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), **_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), **_NOW)
    # search_tsv is a generated column maintained by Postgres; intentionally not mapped.
