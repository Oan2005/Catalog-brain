"""Async Alembic environment. Migrations are hand-written SQL (no autogenerate) on purpose:
you are here to learn schema design, so you write and review every statement."""
import asyncio
import os

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

config = context.config


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    connect_args = {"ssl": "require"} if os.environ.get("DATABASE_SSL", "").lower() in ("1", "true") else {}
    engine = create_async_engine(os.environ["MIGRATION_DATABASE_URL"], connect_args=connect_args)
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline mode is not supported; run against a live database.")
asyncio.run(_run_async())
