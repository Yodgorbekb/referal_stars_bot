from sqlalchemy import inspect


async def migrate_user_phone_verification(connection) -> None:
    """Add phone-verification columns to databases created before this feature."""
    def upgrade(sync_connection) -> None:
        inspector = inspect(sync_connection)
        if "users" not in inspector.get_table_names():
            return
        existing = {column["name"] for column in inspector.get_columns("users")}
        if "phone_number" not in existing:
            sync_connection.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN phone_number VARCHAR(32)"
            )
        if "phone_verified" not in existing:
            sync_connection.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN phone_verified BOOLEAN NOT NULL DEFAULT FALSE"
            )

    await connection.run_sync(upgrade)
