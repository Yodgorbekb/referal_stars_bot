import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from app.db.migrations import migrate_user_phone_verification


def test_phone_verification_migration_preserves_existing_users():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id BIGINT)"
            )
            await connection.exec_driver_sql(
                "INSERT INTO users (id, telegram_id) VALUES (1, 123456)"
            )

            await migrate_user_phone_verification(connection)

            result = await connection.exec_driver_sql(
                "SELECT telegram_id, phone_number, phone_verified FROM users WHERE id = 1"
            )
            row = result.one()
            assert row[0] == 123456
            assert row[1] is None
            assert row[2] in (False, 0)

        await engine.dispose()

    asyncio.run(scenario())
