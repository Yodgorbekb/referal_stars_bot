from app.db.session import normalize_database_url


def test_postgres_urls_use_asyncpg_driver():
    assert normalize_database_url(
        "postgresql://user:pass@host:5432/db"
    ) == "postgresql+asyncpg://user:pass@host:5432/db"
    assert normalize_database_url(
        "postgres://user:pass@host:5432/db"
    ) == "postgresql+asyncpg://user:pass@host:5432/db"


def test_sqlite_url_is_unchanged():
    url = "sqlite+aiosqlite:///./mybot.db"
    assert normalize_database_url(url) == url
