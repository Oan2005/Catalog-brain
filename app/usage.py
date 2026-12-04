"""Per-tenant usage tracking. Call it right after every provider call, inside the tenant session.

    result = await providers.llm.chat(messages)
    await record_usage(session, kind="llm", provider=providers.llm.name,
                       model=result.model, usage=result.usage)

Rows are append-only for the API role (see migration 0003) and hidden from other tenants by RLS.
"""
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.providers.base import Usage


async def record_usage(
    session: AsyncSession,
    *,
    kind: Literal["llm", "embedding", "rerank"],
    provider: str,
    model: str,
    usage: Usage,
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO usage_events (tenant_id, kind, provider, model, input_tokens, output_tokens, cost_usd)
            VALUES (:tenant_id, :kind, :provider, :model, :input_tokens, :output_tokens, :cost_usd)
            """
        ),
        {
            "tenant_id": session.info["tenant_id"],
            "kind": kind,
            "provider": provider,
            "model": model,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cost_usd": usage.cost_usd,
        },
    )
