import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest
import pytest_asyncio
from testcontainers.postgres import PostgresContainer

ROOT = Path(__file__).resolve().parent.parent
DB = "catalog_brain"


@pytest.fixture(scope="session")
def db_urls():
    """Real Postgres + pgvector in Docker, migrated with the real migrations."""
    with PostgresContainer(
        "pgvector/pgvector:pg16", username="postgres", password="postgres", dbname=DB
    ) as pg:
        host, port = pg.get_container_host_ip(), int(pg.get_exposed_port(5432))
        owner = f"postgresql+asyncpg://postgres:postgres@{host}:{port}/{DB}"
        app = f"postgresql+asyncpg://app_user:app_password@{host}:{port}/{DB}"

        async def init() -> None:
            last: Exception | None = None
            for _ in range(30):  # the container restarts once during init; retry briefly
                try:
                    conn = await asyncpg.connect(f"postgresql://postgres:postgres@{host}:{port}/{DB}")
                    break
                except Exception as exc:  # noqa: BLE001
                    last = exc
                    await asyncio.sleep(1)
            else:
                raise RuntimeError("Postgres did not become ready") from last
            try:
                await conn.execute((ROOT / "docker/initdb/01-init.sql").read_text())
            finally:
                await conn.close()

        asyncio.run(init())
        env = {**os.environ, "MIGRATION_DATABASE_URL": owner, "DATABASE_URL": app}
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True
        )
        os.environ.update(
            DATABASE_URL=app,
            MIGRATION_DATABASE_URL=owner,
            EMBEDDING_PROVIDER="fake",  # tests never call a paid or networked model
            LLM_PROVIDER="fake",
        )
        yield owner, app


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(db_urls):
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import app

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _tenant_headers(owner_url: str, label: str) -> dict[str, str]:
    from app.cli import create_tenant

    _, key = await create_tenant(owner_url, f"Tenant {label}", f"{label}-{uuid.uuid4().hex[:8]}")
    return {"X-API-Key": key}


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def tenant_a(db_urls):
    return await _tenant_headers(db_urls[0], "a")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def tenant_b(db_urls):
    return await _tenant_headers(db_urls[0], "b")


def unique_sku() -> str:
    return f"sku-{uuid.uuid4().hex[:10]}"

