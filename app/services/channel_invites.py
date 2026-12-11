import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import ChannelInvite, Referral, User
from app.services.runtime_settings import get_active_channels

logger = logging.getLogger(__name__)


async def issue_user_channel_invites(
    session: AsyncSession, bot: Bot, *, telegram_id: int
) -> list[tuple[str, str]]:
    """Create one personal join-request link per active required channel."""
    settings = get_settings()
    user_result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        return []

    referral_result = await session.execute(
        select(Referral)
        .where(Referral.referred_user_id == user.id)
        .order_by(Referral.id.desc())
    )
    referral = referral_result.scalars().first()
    channels = await get_active_channels(session)
    links: list[tuple[str, str]] = []
    expires_at = int(time.time()) + settings.channel_invite_ttl_seconds

    for configured_channel in channels:
        try:
            chat = await bot.get_chat(configured_channel.chat_id)
        except TelegramAPIError:
            logger.exception("Cannot access required channel %s", configured_channel.chat_id)
            continue

        try:
            membership = await bot.get_chat_member(chat.id, telegram_id)
            membership_status = getattr(membership.status, "value", membership.status)
            already_member = membership_status in {"member", "administrator", "creator"} or (
                membership_status == "restricted" and bool(getattr(membership, "is_member", False))
            )
        except TelegramAPIError:
            already_member = False

        if already_member:
            old_joined = await session.execute(
                select(ChannelInvite).where(
                    ChannelInvite.target_telegram_id == telegram_id,
                    ChannelInvite.channel_id == str(chat.id),
                    ChannelInvite.status == "active",
                )
            )
            for previous in old_joined.scalars().all():
                previous.status = "revoked"
            continue

        old_result = await session.execute(
            select(ChannelInvite).where(
                ChannelInvite.target_telegram_id == telegram_id,
                ChannelInvite.channel_id == str(chat.id),
                ChannelInvite.status == "active",
            )
        )
        for previous in old_result.scalars().all():
            try:
                await bot.revoke_chat_invite_link(
                    chat_id=chat.id,
                    invite_link=previous.invite_link,
                )
            except TelegramAPIError as exc:
                logger.warning("Could not revoke previous invite link: %s", exc)
            previous.status = "revoked"

        try:
            invite = await bot.create_chat_invite_link(
                chat_id=chat.id,
                name=f"ref-{telegram_id}"[:32],
                expire_date=expires_at,
                creates_join_request=True,
            )
        except TelegramAPIError:
            logger.exception("Could not create personal invite for channel %s", chat.id)
            continue

        session.add(ChannelInvite(
            target_telegram_id=telegram_id,
            referral_id=referral.id if referral else None,
            channel_id=str(chat.id),
            invite_link=invite.invite_link,
            status="active",
            expires_at=expires_at,
        ))
        links.append((configured_channel.title, invite.invite_link))

    await session.commit()
    return links


async def issue_user_channel_invite(
    session: AsyncSession, bot: Bot, *, telegram_id: int
) -> str | None:
    """Backward-compatible helper; returns the first channel invite."""
    links = await issue_user_channel_invites(session, bot, telegram_id=telegram_id)
    return links[0][1] if links else None
