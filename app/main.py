from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from sqlalchemy import text

from app.config import get_settings
from app.db import make_engine, make_sessionmaker
from app.providers import Providers
from app.routers import catalog


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    engine = make_engine(
        settings.database_url, pool_mode=settings.database_pool_mode, ssl=settings.database_ssl
    )
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    app.state.providers = Providers(settings)
    yield
    await app.state.providers.aclose()
    await engine.dispose()


app = FastAPI(title="Catalog Brain", version="0.2.0", lifespan=lifespan)
app.include_router(catalog.router)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/health/db")
async def health_db(request: Request):
    async with request.app.state.sessionmaker() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok"}
