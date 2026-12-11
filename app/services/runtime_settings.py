from __future__ import annotations

from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import BotAdmin, BotSetting, RequiredChannel, WithdrawalRequest

DEFAULT_SETTINGS = {
    "referral_reward_amount": "1000",
    "withdrawal_threshold_uzs": "20000",
    "stars_per_withdrawal": "100",
    "stars_min_referrals": "20",
    "cash_payout_enabled": "1",
    "stars_payout_enabled": "1",
    "subscription_enabled": "1",
}



async def get_setting(session: AsyncSession, key: str, default: str) -> str:
    row = await session.get(BotSetting, key)
    return row.value if row else default


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(BotSetting, key)
    if row is None:
        session.add(BotSetting(key=key, value=value))
    else:
        row.value = value
    await session.commit()


async def get_int_setting(session: AsyncSession, key: str, default: int) -> int:
    raw = await get_setting(session, key, str(default))
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return default


async def get_active_channels(session: AsyncSession) -> list[RequiredChannel]:
    result = await session.execute(
        select(RequiredChannel)
        .where(RequiredChannel.is_active.is_(True))
        .order_by(RequiredChannel.id.asc())
    )
    return list(result.scalars().all())


async def get_admin_ids(session: AsyncSession) -> set[int]:
    result = await session.execute(select(BotAdmin.telegram_id))
    ids = {int(value) for value in result.scalars().all()}
    if ids:
        return ids
    return set(get_settings().admin_id_list)


async def is_admin(session: AsyncSession, telegram_id: int) -> bool:
    existing_admins = await session.execute(select(BotAdmin.id).limit(1))
    if existing_admins.scalar_one_or_none() is None:
        # Bootstrap fallback only before the database has its first admin.
        return telegram_id in get_settings().admin_id_list
    result = await session.execute(
        select(BotAdmin.id).where(BotAdmin.telegram_id == telegram_id)
    )
    return result.scalar_one_or_none() is not None


async def is_owner(session: AsyncSession, telegram_id: int) -> bool:
    result = await session.execute(
        select(BotAdmin.id).where(
            BotAdmin.telegram_id == telegram_id,
            BotAdmin.role == "owner",
        )
    )
    return result.scalar_one_or_none() is not None


async def initialize_runtime_config(session: AsyncSession, bot) -> None:
    """Seed DB-backed settings and initial channel/admin records from .env once."""
    env = get_settings()
    for key, default in {
        "referral_reward_amount": str(env.referral_reward_amount),
        "withdrawal_threshold_uzs": str(env.withdrawal_threshold_uzs),
        "stars_per_withdrawal": "100",
        "stars_min_referrals": "20",
        "cash_payout_enabled": "1",
        "stars_payout_enabled": "1",
        "subscription_enabled": "1",
    }.items():
        if await session.get(BotSetting, key) is None:
            session.add(BotSetting(key=key, value=default))


    admins_result = await session.execute(select(BotAdmin.id).limit(1))
    if admins_result.scalar_one_or_none() is None:
        initial_admins = sorted(env.admin_id_list)
        for index, telegram_id in enumerate(initial_admins):
            session.add(BotAdmin(
                telegram_id=telegram_id,
                role="owner" if index == 0 else "admin",
                added_by=None,
            ))

    channels_result = await session.execute(select(RequiredChannel.id).limit(1))
    if channels_result.scalar_one_or_none() is None and env.channel_id:
        try:
            chat = await bot.get_chat(env.channel_id)
            chat_id = str(chat.id)
            title = chat.title or chat.username or chat_id
            username = chat.username
        except TelegramAPIError:
            chat_id = str(env.channel_id)
            title = str(env.channel_id)
            username = None
        session.add(RequiredChannel(
            chat_id=chat_id,
            title=title,
            username=username,
            is_active=True,
        ))

    await session.commit()



async def recover_interrupted_payouts(session: AsyncSession) -> None:
    """Move unfinished gift sends to manual review after an unclean process restart."""
    result = await session.execute(
        select(WithdrawalRequest).where(WithdrawalRequest.status == "processing")
    )
    for request in result.scalars().all():
        request.status = "needs_review"
    await session.commit()
