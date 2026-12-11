from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import app.db.models
from app.api.routes import dashboard, health, me
from app.config import get_settings
from app.db.base import Base
from app.db.session import engine
from app.db.migrations import migrate_user_phone_verification

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await migrate_user_phone_verification(connection)
    yield
    await engine.dispose()


app = FastAPI(title=settings.app_name, version='0.2.0', lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=['GET', 'POST', 'OPTIONS'],
    allow_headers=['*'],
)
app.include_router(health.router)
app.include_router(me.router)
app.include_router(dashboard.router)
