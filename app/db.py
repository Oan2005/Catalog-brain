import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import Header, HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.models import ApiKey


def make_engine(
    url: str, *, pool_mode: Literal["direct", "transaction"] = "direct", ssl: bool = False
) -> AsyncEngine:
    """Async engine.

    direct:      a normal client-side pool. Right for local Docker Postgres and for Supabase direct or
                 session-mode connections, which keep prepared statements working.
    transaction: Supabase's transaction-mode pooler hands every transaction to a different server
                 connection, so asyncpg's prepared statements break ("prepared statement ... does not
                 exist"). Turn the caches off, give statements unique names, and let the pooler do the
                 pooling instead of keeping our own pool on top of it.
    """
    connect_args: dict = {}
    kwargs: dict = {"pool_pre_ping": True}
    if ssl:
        connect_args["ssl"] = "require"
    if pool_mode == "transaction":
        connect_args.update(
            statement_cache_size=0,
            prepared_statement_cache_size=0,
            prepared_statement_name_func=lambda: f"__asyncpg_{uuid.uuid4()}__",
        )
        kwargs["poolclass"] = NullPool
    else:
        kwargs.update(pool_size=10, max_overflow=10)
    return create_async_engine(url, connect_args=connect_args, **kwargs)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def set_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Scope the current transaction to one tenant. Row-level security reads this setting.

    set_config(..., true) is transaction-local: it is gone at commit/rollback, so a pooled
    connection can never leak one tenant's id into the next request. Background workers call this
    too, at the start of every job.
    """
    await session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})
    session.info["tenant_id"] = tenant_id


async def tenant_session(
    request: Request, x_api_key: str | None = Header(default=None)
) -> AsyncIterator[AsyncSession]:
    """One transaction per request, scoped to the tenant that owns the API key."""
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header")

    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        tenant_id = await session.scalar(
            select(ApiKey.tenant_id).where(
                ApiKey.key_hash == hash_api_key(x_api_key), ApiKey.revoked_at.is_(None)
            )
        )
        if tenant_id is None:
            raise HTTPException(status_code=401, detail="Invalid API key")
        await set_tenant(session, tenant_id)
        yield session
