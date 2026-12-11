from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings


def normalize_database_url(database_url: str) -> str:
    """Use asyncpg for Railway/Postgres URLs with the default SQLAlchemy scheme."""
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+asyncpg://", 1)
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return database_url


settings = get_settings()
engine = create_async_engine(normalize_database_url(settings.database_url), echo=False)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session():
    async with AsyncSessionLocal() as session:
        yield session
