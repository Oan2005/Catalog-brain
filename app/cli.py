"""Admin CLI. Connects as the OWNER role (it must write to tenants/api_keys).

    python -m app.cli create-tenant --name "La Lumiere" --slug la-lumiere
"""
import argparse
import asyncio
import secrets
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.db import hash_api_key


async def create_tenant(
    owner_url: str, name: str, slug: str, language: str = "ar", ssl: bool = False
) -> tuple[uuid.UUID, str]:
    """Returns (tenant_id, api_key). The raw key is only ever visible here, once."""
    api_key = "cb_" + secrets.token_urlsafe(32)
    engine = create_async_engine(owner_url, connect_args={"ssl": "require"} if ssl else {})
    try:
        async with engine.begin() as conn:
            tenant_id = (
                await conn.execute(
                    text(
                        "INSERT INTO tenants (name, slug, default_language) "
                        "VALUES (:n, :s, :l) RETURNING id"
                    ),
                    {"n": name, "s": slug, "l": language},
                )
            ).scalar_one()
            await conn.execute(
                text("INSERT INTO api_keys (tenant_id, key_hash, label) VALUES (:t, :h, 'default')"),
                {"t": tenant_id, "h": hash_api_key(api_key)},
            )
    finally:
        await engine.dispose()
    return tenant_id, api_key


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-tenant")
    p.add_argument("--name", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--language", default="ar", choices=["ar", "en"])
    args = parser.parse_args()

    settings = get_settings()
    tenant_id, api_key = asyncio.run(
        create_tenant(
            settings.migration_database_url, args.name, args.slug, args.language, ssl=settings.database_ssl
        )
    )
    print(f"tenant_id: {tenant_id}\nX-API-Key: {api_key}\n(store it now, it cannot be shown again)")


if __name__ == "__main__":
    main()
