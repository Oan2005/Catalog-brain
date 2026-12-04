"""Catalog endpoints.

Notice what is NOT here: no `WHERE tenant_id = ...` in any query. Row-level security in
Postgres does that, and tests/test_catalog.py proves it. Don't add tenant filters "to be safe";
if RLS ever breaks, you want a failing test, not a silently patched leak.
"""
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenant_session
from app.models import Category, Product
from app.schemas import CategoryCreate, CategoryOut, ProductCreate, ProductOut, ProductUpdate, SearchHit

router = APIRouter(prefix="/v1")
Session = Annotated[AsyncSession, Depends(tenant_session)]


async def _save(session: AsyncSession, obj: Category | Product) -> None:
    session.add(obj)
    try:
        await session.flush()
    except IntegrityError as exc:  # duplicate sku/slug, or a category from another tenant
        raise HTTPException(status_code=409, detail="Conflict or invalid reference") from exc
    await session.refresh(obj)


@router.post("/categories", response_model=CategoryOut, status_code=201)
async def create_category(body: CategoryCreate, session: Session):
    category = Category(tenant_id=session.info["tenant_id"], **body.model_dump())
    await _save(session, category)
    return category


@router.get("/categories", response_model=list[CategoryOut])
async def list_categories(session: Session):
    return (await session.scalars(select(Category).order_by(Category.slug))).all()


@router.post("/products", response_model=ProductOut, status_code=201)
async def create_product(body: ProductCreate, session: Session):
    product = Product(tenant_id=session.info["tenant_id"], **body.model_dump())
    await _save(session, product)
    return product


@router.get("/products/{product_id}", response_model=ProductOut)
async def get_product(product_id: uuid.UUID, session: Session):
    product = await session.get(Product, product_id)
    if product is None:  # also what another tenant's product looks like: it does not exist
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@router.patch("/products/{product_id}", response_model=ProductOut)
async def update_product(product_id: uuid.UUID, body: ProductUpdate, session: Session):
    product = await session.get(Product, product_id)
    if product is None:  # same as get_product: another tenant's product does not exist
        raise HTTPException(status_code=404, detail="Product not found")
    changes = body.model_dump(exclude_unset=True)
    if not (changes.get("name_ar", product.name_ar) or changes.get("name_en", product.name_en)):
        raise HTTPException(status_code=422, detail="name_ar or name_en is required")
    for field, value in changes.items():
        setattr(product, field, value)
    await _save(session, product)
    return product


@router.delete("/products/{product_id}", status_code=204)
async def delete_product(product_id: uuid.UUID, session: Session) -> None:
    product = await session.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    await session.delete(product)
    try:
        await session.flush()
    except IntegrityError as exc:  # order_items -> products has no ON DELETE: orders keep their products
        raise HTTPException(
            status_code=409, detail="Product has been ordered and cannot be deleted"
        ) from exc


@router.get("/products", response_model=list[ProductOut])
async def list_products(
    session: Session,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    stmt = select(Product).order_by(Product.created_at.desc(), Product.id).limit(limit).offset(offset)
    return (await session.scalars(stmt)).all()


@router.get("/search", response_model=list[SearchHit])
async def search_products(
    session: Session,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    """Week 1: plain full-text search. Week 2 replaces this with hybrid (FTS + vectors)."""
    rows = await session.execute(
        text(
            """
            SELECT id, sku, name_ar, name_en, price, ts_rank(search_tsv, query) AS rank
            FROM products, plainto_tsquery('simple', :q) AS query
            WHERE is_active AND search_tsv @@ query
            ORDER BY rank DESC, id
            LIMIT :limit
            """
        ),
        {"q": q, "limit": limit},
    )
    return [SearchHit(**row._mapping) for row in rows]
