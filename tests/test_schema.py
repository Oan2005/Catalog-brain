"""Schema, privilege and vector tests against the real migrated Postgres container."""
import uuid

import asyncpg
import pytest
from sqlalchemy import text

from app.cli import create_tenant
from app.db import set_tenant
from app.providers.base import Usage
from app.providers.fake import FakeEmbeddings
from app.usage import record_usage


def pg(url: str) -> str:
    return url.replace("+asyncpg", "")


def vec_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


async def new_tenant(owner_url: str, label: str) -> uuid.UUID:
    tenant_id, _ = await create_tenant(owner_url, f"T {label}", f"{label}-{uuid.uuid4().hex[:8]}")
    return tenant_id


async def test_vector_columns_are_1024_dimensions(db_urls):
    conn = await asyncpg.connect(pg(db_urls[0]))
    try:
        for table, column in [("chunks", "embedding"), ("product_embeddings", "embedding")]:
            sql = (
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                f"WHERE attrelid = '{table}'::regclass AND attname = '{column}'"
            )
            assert await conn.fetchval(sql) == "vector(1024)"
    finally:
        await conn.close()


async def test_api_role_has_least_privilege(db_urls):
    conn = await asyncpg.connect(pg(db_urls[1]))  # app_user
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("INSERT INTO tenants (name, slug) VALUES ('evil', 'evil')")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("UPDATE usage_events SET input_tokens = 0")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("DELETE FROM usage_events")
    finally:
        await conn.close()


async def test_usage_events_are_isolated_per_tenant(client, db_urls):
    from app.main import app

    tenant_a = await new_tenant(db_urls[0], "usage-a")
    tenant_b = await new_tenant(db_urls[0], "usage-b")
    sessionmaker = app.state.sessionmaker

    async with sessionmaker() as session, session.begin():
        await set_tenant(session, tenant_a)
        await record_usage(
            session,
            kind="llm",
            provider="openrouter",
            model="a/model",
            usage=Usage(input_tokens=120, output_tokens=30, cost_usd=0.0004),
        )
        await record_usage(
            session, kind="embedding", provider="fake", model="m", usage=Usage(input_tokens=9)
        )
        assert await session.scalar(text("SELECT count(*) FROM usage_events")) == 2

    async with sessionmaker() as session, session.begin():
        await set_tenant(session, tenant_b)
        assert await session.scalar(text("SELECT count(*) FROM usage_events")) == 0


async def test_vector_search_returns_closest_chunk_and_respects_tenancy(client, db_urls):
    from app.main import app

    tenant_a = await new_tenant(db_urls[0], "vec-a")
    tenant_b = await new_tenant(db_urls[0], "vec-b")
    embedder = FakeEmbeddings(dim=1024)
    sessionmaker = app.state.sessionmaker
    passages = [
        "date maamoul box of twelve",
        "dark chocolate cake with hazelnuts",
        "delivery to Irbid takes two days",
    ]

    async with sessionmaker() as session, session.begin():
        await set_tenant(session, tenant_a)
        doc_id = await session.scalar(
            text(
                "INSERT INTO documents (tenant_id, title, content_hash) "
                "VALUES (:t, 'sheet', :h) RETURNING id"
            ),
            {"t": tenant_a, "h": uuid.uuid4().hex},
        )
        embedded = await embedder.embed_documents(passages)
        for i, (content, vector) in enumerate(zip(passages, embedded.vectors, strict=True)):
            await session.execute(
                text(
                    "INSERT INTO chunks (tenant_id, document_id, chunk_index, content, embedding, embedding_model) "
                    "VALUES (:t, :d, :i, :c, CAST(CAST(:e AS text) AS vector), :m)"
                ),
                {"t": tenant_a, "d": doc_id, "i": i, "c": content, "e": vec_literal(vector), "m": embedder.model},
            )

    query_vector = (await embedder.embed_query("maamoul dates")).vectors[0]
    search = text(
        "SELECT content FROM chunks ORDER BY embedding <=> CAST(CAST(:q AS text) AS vector) LIMIT 1"
    )

    async with sessionmaker() as session, session.begin():
        await set_tenant(session, tenant_a)
        top = await session.scalar(search, {"q": vec_literal(query_vector)})
        assert top == "date maamoul box of twelve"

    async with sessionmaker() as session, session.begin():
        await set_tenant(session, tenant_b)  # another shop must not see those chunks at all
        assert await session.scalar(search, {"q": vec_literal(query_vector)}) is None
