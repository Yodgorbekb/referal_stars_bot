import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

import app.db.models  # noqa: F401 - register ORM models before create_all.
from app.bot.handlers import router
from app.config import get_settings
from app.db.base import Base
from app.db.session import AsyncSessionLocal, engine
from app.db.migrations import migrate_user_phone_verification
from app.services.runtime_settings import (
    initialize_runtime_config,
    recover_interrupted_payouts,
)

logger = logging.getLogger(__name__)


async def main() -> None:
    settings = get_settings()
    if not settings.bot_token:
        raise RuntimeError('BOT_TOKEN is missing. Add it to .env')

    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await migrate_user_phone_verification(connection)

    bot = Bot(token=settings.bot_token)
    async with AsyncSessionLocal() as session:
        await initialize_runtime_config(session, bot)
        await recover_interrupted_payouts(session)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    # Public command menu: never expose the private /admin entry point.
    await bot.set_my_commands([
        BotCommand(command='start', description='Botni boshlash'),
        BotCommand(command='profile', description='Shaxsiy kabinet'),
        BotCommand(command='referral', description='Taklif havolam'),
        BotCommand(command='balance', description='Balans va yechish'),
        BotCommand(command='history', description='Operatsiyalar tarixi'),
        BotCommand(command='help', description='Yordam'),
        BotCommand(command='id', description='Telegram ID ni ko‘rish'),
    ])
    try:
        allowed_updates = dispatcher.resolve_used_update_types()
        logger.info('Polling started. Allowed updates: %s', allowed_updates)
        await dispatcher.start_polling(bot, allowed_updates=allowed_updates)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
