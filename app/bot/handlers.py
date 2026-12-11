import html
import logging
import time
from collections import deque
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, ChatJoinRequest, ChatMemberUpdated, Message
from sqlalchemy import delete, func, select

from app.bot.keyboards import (
    admin_channels_keyboard,
    admin_dashboard_keyboard,
    admin_list_keyboard,
    admin_payout_keyboard,
    admin_payout_proof_keyboard,
    admin_settings_keyboard,
    admin_support_reply_keyboard,
    contact_request_keyboard,
    main_reply_keyboard,
    payout_options_keyboard,
    subscription_keyboard,
    test_payout_admin_keyboard,
)
from app.config import get_settings
from app.db.models import (
    BotAdmin,
    ChannelInvite,
    PayoutProof,
    Referral,
    RequiredChannel,
    TestReferral,
    TestWalletLedger,
    TestWithdrawalRequest,
    User,
    WalletLedger,
    WithdrawalRequest,
)
from app.db.session import AsyncSessionLocal
from app.services.channel_invites import (
    issue_user_channel_invites,
)
from app.services.referrals import get_or_create_user
from app.services.runtime_settings import (
    get_active_channels,
    get_admin_ids,
    get_int_setting,
    get_setting,
    is_admin,
    is_owner,
    set_setting,
)

logger = logging.getLogger(__name__)
router = Router()


class AdminInput(StatesGroup):
    channel_chat_id = State()
    admin_telegram_id = State()
    referral_reward = State()
    withdrawal_threshold = State()
    stars_per_withdrawal = State()
    stars_min_referrals = State()
    payout_proof = State()


class SupportInput(StatesGroup):
    user_message = State()
    admin_reply = State()


_support_message_times: dict[int, deque[float]] = {}
SUPPORT_COOLDOWN_SECONDS = 15
SUPPORT_MAX_MESSAGES_PER_HOUR = 8


async def ensure_user_verified(message: Message) -> bool:
    if not message.from_user:
        return False
    async with AsyncSessionLocal() as session:
        admin = await is_admin(session, message.from_user.id)
        user = await get_user_by_telegram_id(session, message.from_user.id)
        enabled = await get_setting(session, "subscription_enabled", "1")
        channels = await get_active_channels(session)
    if admin:
        return True
    if not user:
        await message.answer("Avval /start buyrug‘ini yuboring.")
        return False
    subscribed = await user_is_subscribed(message.bot, message.from_user.id) if enabled == "1" and channels else True
    if not subscribed:
        links = []
        if user:
            async with AsyncSessionLocal() as session:
                links = await issue_user_channel_invites(session, message.bot, telegram_id=message.from_user.id)
        await message.answer("🔒 <b>Avval barcha majburiy kanallarga obuna bo‘ling.</b>\n"
                             "Kanallarga qo‘shilgach, “Obunani tekshirish” tugmasini bosing.",
                             parse_mode="HTML", reply_markup=subscription_keyboard(links))
        return False
    if not user or not user.phone_verified or not user.phone_number:
        await message.answer("📱 <b>Telefon raqamingizni Telegram kontakti orqali tasdiqlang.</b>\n"
                             "Faqat maxsus tugma qabul qilinadi; raqamni qo‘lda yozmang.",
                             parse_mode="HTML", reply_markup=contact_request_keyboard())
        return False
    return True


async def get_user_by_telegram_id(session, telegram_id: int) -> User | None:
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    return result.scalar_one_or_none()


async def get_balance(session, user_id: int) -> int:
    """Return only the user's UZS wallet balance."""
    result = await session.execute(
        select(func.coalesce(func.sum(WalletLedger.amount_minor), 0))
        .where(WalletLedger.user_id == user_id, WalletLedger.currency == 'UZS')
    )
    return int(result.scalar_one() or 0)





async def get_referral_counts(session, user_id: int) -> tuple[int, int]:
    total_result = await session.execute(
        select(func.count(Referral.id)).where(Referral.inviter_user_id == user_id)
    )
    qualified_result = await session.execute(
        select(func.count(Referral.id)).where(
            Referral.inviter_user_id == user_id,
            Referral.status == 'qualified',
        )
    )
    return int(total_result.scalar_one()), int(qualified_result.scalar_one())


async def get_verified_referral_count(session, user_id: int) -> int:
    """Count only referred users who completed both qualification checks."""
    result = await session.execute(
        select(func.count(Referral.id))
        .join(User, User.id == Referral.referred_user_id)
        .where(
            Referral.inviter_user_id == user_id,
            Referral.status == "qualified",
            User.phone_verified.is_(True),
            User.phone_number.is_not(None),
        )
    )
    return int(result.scalar_one() or 0)


async def get_test_referral_counts(session, owner_user_id: int) -> tuple[int, int]:
    total = await session.execute(
        select(func.count(TestReferral.id)).where(TestReferral.owner_user_id == owner_user_id)
    )
    qualified = await session.execute(
        select(func.count(TestReferral.id)).where(
            TestReferral.owner_user_id == owner_user_id,
            TestReferral.status == "qualified",
        )
    )
    return int(total.scalar_one() or 0), int(qualified.scalar_one() or 0)


async def get_test_balance(session, owner_user_id: int) -> int:
    result = await session.execute(
        select(func.coalesce(func.sum(TestWalletLedger.amount_minor), 0)).where(
            TestWalletLedger.owner_user_id == owner_user_id,
            TestWalletLedger.currency == "UZS",
        )
    )
    return int(result.scalar_one() or 0)


async def qualify_referral_if_subscribed(bot, telegram_id: int) -> None:
    """Credit the single UZS wallet once a referred user qualifies."""
    if not await user_is_subscribed(bot, telegram_id):
        return
    async with AsyncSessionLocal() as verify_session:
        verified_user = await get_user_by_telegram_id(verify_session, telegram_id)
        if verified_user is None or not verified_user.phone_verified or not verified_user.phone_number:
            return

    settings = get_settings()
    inviter_telegram_id: int | None = None
    reward_amount = 0
    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, telegram_id)
        if user is None:
            return
        result = await session.execute(
            select(Referral).where(
                Referral.referred_user_id == user.id,
                Referral.status == 'pending',
            )
        )
        referral = result.scalar_one_or_none()
        if referral is None:
            return

        reward_amount = await get_int_setting(
            session, 'referral_reward_amount', settings.referral_reward_amount
        )
        ledger_reference = f'referral:{referral.id}'
        existing = await session.execute(
            select(WalletLedger.id).where(WalletLedger.reference == ledger_reference)
        )
        if existing.scalar_one_or_none() is None and reward_amount > 0:
            session.add(WalletLedger(
                user_id=referral.inviter_user_id,
                amount_minor=reward_amount,
                currency='UZS',
                event_type='referral_reward',
                reference=ledger_reference,
            ))

        referral.status = 'qualified'
        inviter = await session.get(User, referral.inviter_user_id)
        inviter_telegram_id = inviter.telegram_id if inviter else None
        await session.commit()

    if inviter_telegram_id:
        try:
            await bot.send_message(
                inviter_telegram_id,
                '🎉 Taklif qilgan foydalanuvchingiz barcha majburiy kanallarga obuna bo‘ldi! '
                f'Hisobingizga <b>{reward_amount:,} so‘m</b> qo‘shildi.',
                parse_mode='HTML',
            )
        except TelegramAPIError:
            logger.exception('Could not notify inviter about qualified referral.')


def referral_url(bot_username: str, code: str) -> str:
    return f'https://t.me/{bot_username}?start=ref_{code}'


async def user_is_subscribed(bot, telegram_id: int) -> bool:
    async with AsyncSessionLocal() as session:
        enabled = await get_setting(session, "subscription_enabled", "1")
        channels = await get_active_channels(session)
    if enabled != "1" or not channels:
        return True

    for channel in channels:
        try:
            member = await bot.get_chat_member(channel.chat_id, telegram_id)
        except TelegramAPIError:
            logger.exception("Could not verify membership in channel %s", channel.chat_id)
            return False
        status = getattr(member.status, "value", member.status)
        is_member = status in {"member", "administrator", "creator"} or (
            status == "restricted" and bool(getattr(member, "is_member", False))
        )
        if not is_member:
            return False
    return True


async def require_subscription(message: Message) -> bool:
    return not await ensure_user_verified(message)


async def send_start(message: Message) -> None:
    if not message.from_user:
        return
    args = (message.text or '').partition(' ')[2].strip()
    code = args.removeprefix('ref_') if args.startswith('ref_') else None
    async with AsyncSessionLocal() as session:
        user, created = await get_or_create_user(
            session,
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            referral_code=code,
        )
        phone_verified = bool(user.phone_verified and user.phone_number)
        subscription_enabled = await get_setting(session, "subscription_enabled", "1")
        channels = await get_active_channels(session)

    is_member = await user_is_subscribed(message.bot, message.from_user.id) if subscription_enabled == "1" and channels else True
    if not is_member:
        async with AsyncSessionLocal() as session:
            channel_links = await issue_user_channel_invites(session, message.bot, telegram_id=message.from_user.id)
        await message.answer(
            "🔒 <b>Birinchi tasdiqlash: majburiy kanallarga obuna bo‘ling.</b>\n\n"
            "1. Har bir kanalga qo‘shiling.\n2. So‘ng “Obunani tekshirish” tugmasini bosing.",
            parse_mode="HTML",
            reply_markup=subscription_keyboard(channel_links),
        )
        return

    if not phone_verified:
        await message.answer(
            "✅ Kanal obunasi tasdiqlandi!\n\n"
            "📱 <b>Ikkinchi tasdiqlash: Telegram telefon kontaktingizni ulashing.</b>\n"
            "Faqat pastdagi maxsus tugma orqali yuborilgan kontakt qabul qilinadi. "
            "Telefon raqamini qo‘lda yozish ishlamaydi. Raqam tasdiqlash va suiiste’molni cheklash uchun bot bazasida saqlanadi.",
            parse_mode="HTML",
            reply_markup=contact_request_keyboard(),
        )
        return

    await qualify_referral_if_subscribed(message.bot, message.from_user.id)
    await message.answer(
        "✅ <b>Ikki bosqichli tekshiruv muvaffaqiyatli yakunlandi.</b>\n"
        + ("Yangi akkauntingiz yaratildi." if created else "Hisobingiz tayyor."),
        parse_mode="HTML",
        reply_markup=main_reply_keyboard(),
    )



@router.message(CommandStart())
async def start_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    await send_start(message)


async def show_profile(message: Message) -> None:
    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
        if not user:
            await message.answer('Avval /start buyrug‘ini yuboring.')
            return
        total, qualified = await get_referral_counts(session, user.id)
        balance = await get_balance(session, user.id)
        phone_verified = bool(user.phone_verified and user.phone_number)
        owner_mode = get_settings().app_env == 'development' and await is_owner(session, message.from_user.id)
        test_total, test_qualified = (
            await get_test_referral_counts(session, user.id) if owner_mode else (0, 0)
        )
        test_balance = await get_test_balance(session, user.id) if owner_mode else 0
    extra = (
        f'\n\n🧪 <b>TEST ma’lumotlari</b>\nTEST referral: <b>{test_total}</b>\n'
        f'TEST tasdiqlangan: <b>{test_qualified}</b>\nTEST balans: <b>{test_balance:,} so‘m</b>'
        if owner_mode and (test_total > 0 or test_balance > 0) else ''
    )
    await message.answer(
        f'👤 <b>Shaxsiy kabinetingiz</b>\n\n'
        f'🆔 Telegram ID: <code>{message.from_user.id}</code>\n'
        f'📱 Telefon: <b>{"Tasdiqlangan" if phone_verified else "Tasdiqlanmagan"}</b>\n'
        f'🤝 Jami takliflar: <b>{total}</b>\n'
        f'✅ Tasdiqlangan takliflar: <b>{qualified}</b>\n'
        f'💵 Balans: <b>{balance:,} so‘m</b>'
        + extra,
        parse_mode='HTML',
        reply_markup=main_reply_keyboard(),
    )


@router.message(F.contact)
async def contact_verification_handler(message: Message) -> None:
    if not message.from_user or not message.contact:
        return
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer(
            "⛔ Boshqa odamning kontakti qabul qilinmaydi. O‘z Telegram raqamingizni maxsus tugma orqali ulashing.",
            reply_markup=contact_request_keyboard(),
        )
        return
    if not contact.phone_number or len(contact.phone_number) > 32:
        await message.answer("Telefon kontakti yaroqsiz. Qaytadan ulashing.", reply_markup=contact_request_keyboard())
        return

    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
        if user is None:
            await message.answer("Avval /start buyrug‘ini yuboring.")
            return
        user.phone_number = contact.phone_number
        user.phone_verified = True
        await session.commit()

    if not await user_is_subscribed(message.bot, message.from_user.id):
        async with AsyncSessionLocal() as session:
            links = await issue_user_channel_invites(
                session, message.bot, telegram_id=message.from_user.id
            )
        await message.answer(
            "✅ Telegram telefon raqamingiz saqlandi.\n\n"
            "🔒 Endi birinchi tasdiqlashni yakunlang: barcha majburiy kanallarga obuna bo‘ling "
            "va “Obunani tekshirish” tugmasini bosing.",
            reply_markup=subscription_keyboard(links),
        )
        return

    await qualify_referral_if_subscribed(message.bot, message.from_user.id)
    await message.answer(
        "✅ <b>Telefon raqamingiz Telegram kontakti orqali tasdiqlandi!</b>\n"
        "Ikkala tekshiruv ham bajarildi. Endi botdan foydalanishingiz mumkin.",
        parse_mode="HTML",
        reply_markup=main_reply_keyboard(),
    )


@router.message(F.text.regexp(r"^\+?[0-9][0-9 ()-]{5,}$"))
async def reject_manual_phone_input(message: Message) -> None:
    if not message.from_user:
        return
    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
        admin = await is_admin(session, message.from_user.id)
    if user and not user.phone_verified and not admin:
        await message.answer("Telefon raqamini qo‘lda yuborish qabul qilinmaydi. “📱 Telefon raqamni ulashish” tugmasidan foydalaning.",
                             reply_markup=contact_request_keyboard())


@router.message(Command('profile'))
@router.message(F.text == '👤 Kabinet')
async def profile_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    if await require_subscription(message):
        return
    await show_profile(message)


async def show_referrals(message: Message) -> None:
    settings = get_settings()
    bot_info = await message.bot.get_me()
    username = (settings.bot_username or bot_info.username or '').lstrip('@')
    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
        if not user:
            await message.answer('Avval /start buyrug‘ini yuboring.')
            return
        total, qualified = await get_referral_counts(session, user.id)
        balance = await get_balance(session, user.id)
        reward_amount = await get_int_setting(
            session, 'referral_reward_amount', settings.referral_reward_amount
        )
        stars_per_withdrawal = await get_int_setting(session, 'stars_per_withdrawal', 100)
        withdrawal_threshold = await get_int_setting(
            session, 'withdrawal_threshold_uzs', settings.withdrawal_threshold_uzs
        )
        owner_mode = settings.app_env == 'development' and await is_owner(session, message.from_user.id)
        test_total, test_qualified = await get_test_referral_counts(session, user.id) if owner_mode else (0, 0)
        test_balance = await get_test_balance(session, user.id) if owner_mode else 0
    link = referral_url(username, user.referral_code) if username else 'Bot username sozlanmagan.'
    test_description = (
        f'\n\n🧪 <b>TEST hisoboti</b>\nSun’iy takliflar: <b>{test_total}</b>\n'
        f'TEST tasdiqlangan: <b>{test_qualified}</b>\nTEST balans: <b>{test_balance:,} so‘m</b>'
        if owner_mode and (test_total > 0 or test_balance > 0) else ''
    )
    await message.answer(
        '🔗 <b>Taklif qilish</b>\n\n'
        'Quyidagi shaxsiy havolangizni do‘stlaringizga yuboring. '
        f'Har bir tasdiqlangan referral uchun <b>{reward_amount:,} so‘m</b> UZS balansga qo‘shiladi. '
        f'{withdrawal_threshold:,} so‘m yig‘ilganda {stars_per_withdrawal} ⭐ ko‘rinishida ham yechish mumkin.\n\n'
        f'<code>{html.escape(link)}</code>\n\n'
        f'👥 Jami: <b>{total}</b> | ✅ Tasdiqlangan: <b>{qualified}</b>\n'
        f'💵 Balans: <b>{balance:,} so‘m</b>'
        + test_description,
        parse_mode='HTML',
        reply_markup=main_reply_keyboard(),
    )


@router.message(Command('referral'))
@router.message(F.text == '🔗 Taklif qilish')
async def referrals_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    if await require_subscription(message):
        return
    await show_referrals(message)


async def show_balance(message: Message) -> None:
    settings = get_settings()
    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
        if not user:
            await message.answer('Avval /start buyrug‘ini yuboring.')
            return
        balance = await get_balance(session, user.id)
        verified_referrals = await get_verified_referral_count(session, user.id)
        referral_reward = await get_int_setting(
            session, 'referral_reward_amount', settings.referral_reward_amount
        )
        threshold = await get_int_setting(
            session, 'withdrawal_threshold_uzs', settings.withdrawal_threshold_uzs
        )
        stars_per_withdrawal = await get_int_setting(session, 'stars_per_withdrawal', 100)
        stars_min_referrals = await get_int_setting(session, 'stars_min_referrals', 20)
        cash_enabled = await get_setting(session, 'cash_payout_enabled', '1') == '1'
        stars_enabled = await get_setting(session, 'stars_payout_enabled', '1') == '1'
        pending_result = await session.execute(
            select(WithdrawalRequest.id).where(
                WithdrawalRequest.user_id == user.id,
                WithdrawalRequest.status.in_(
                    ['pending', 'processing', 'awaiting_proof', 'needs_review']
                ),
            )
        )
        has_pending = pending_result.scalar_one_or_none() is not None
        owner_mode = settings.app_env == 'development' and await is_owner(session, message.from_user.id)
        test_balance = await get_test_balance(session, user.id) if owner_mode else 0
        test_pending_result = await session.execute(
            select(TestWithdrawalRequest).where(
                TestWithdrawalRequest.owner_user_id == user.id,
                TestWithdrawalRequest.status == 'pending',
            )
        ) if owner_mode else None
        has_test_pending = bool(test_pending_result and test_pending_result.scalars().first())

    stars_equivalent = (
        (balance * stars_per_withdrawal) / threshold
        if threshold > 0 else 0
    )
    stars_equivalent_text = f'{stars_equivalent:,.3f}'.rstrip('0').rstrip('.')
    text = (
        '💰 <b>Hamyoningiz</b>\n\n'
        f'💵 Balans: <b>{balance:,} so‘m</b>\n'
        f'⭐ Hisobiy Stars ekvivalenti: <b>{stars_equivalent_text} ⭐</b>\n'
        f'👥 Tasdiqlangan referral: <b>{verified_referrals}/{stars_min_referrals}</b>\n\n'
        f'Har bir referral bonusi: <b>{referral_reward:,} so‘m</b>\n'
        f'Yechish paketi: <b>{threshold:,} so‘m = {stars_per_withdrawal} ⭐</b>'
    )

    cash_amount = None
    stars_amount = None
    if has_pending:
        text += '\n\n⏳ Yechish so‘rovingiz ko‘rib chiqilmoqda. Bir vaqtning o‘zida ikkinchi so‘rov yuborib bo‘lmaydi.'
    else:
        if cash_enabled and threshold > 0 and balance >= threshold:
            cash_amount = threshold
        if stars_enabled and verified_referrals >= stars_min_referrals and threshold > 0 and balance >= threshold and stars_per_withdrawal > 0:
            stars_amount = stars_per_withdrawal

        if cash_amount is not None or stars_amount is not None:
            text += '\n\n✅ Yechish imkoniyati mavjud. Quyidagi usullardan birini tanlang.'
        else:
            reasons = []
            if cash_enabled and balance < threshold:
                reasons.append(f'Pul yechish uchun yana <b>{max(0, threshold - balance):,} so‘m</b> kerak.')
            elif not cash_enabled:
                reasons.append('💵 Pul yechish vaqtincha o‘chirilgan.')
            if stars_enabled:
                if verified_referrals < stars_min_referrals:
                    reasons.append(
                        f'⭐ Stars uchun yana <b>{stars_min_referrals - verified_referrals} ta</b> tasdiqlangan referral kerak.'
                    )
                if balance < threshold:
                    reasons.append(f'Stars yechish uchun ham balans <b>{threshold:,} so‘m</b> bo‘lishi kerak.')
            else:
                reasons.append('⭐ Stars yechish vaqtincha o‘chirilgan.')
            text += '\n\n' + '\n'.join(reasons)

    test_amount = None
    if owner_mode and test_balance > 0:
        text += (
            f'\n\n🧪 <b>TEST BALANS</b>: <b>{test_balance:,} so‘m</b>\n'
            'Bu mablag‘ haqiqiy pul emas va real payoutga ishlatilmaydi.'
        )
        if has_test_pending:
            text += '\n⏳ Test yechish so‘rovi kutilmoqda.'
        elif test_balance >= threshold:
            test_amount = threshold
            text += '\nTEST tugmasi faqat sinov uchun.'

    keyboard = payout_options_keyboard(cash_amount, stars_amount, test_amount) if (
        cash_amount or stars_amount or test_amount
    ) else None
    await message.answer(text, parse_mode='HTML', reply_markup=keyboard)


@router.message(Command('balance'))
@router.message(F.text == '💰 Balans')
async def balance_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    if await require_subscription(message):
        return
    await show_balance(message)


async def admin_summary_text(session) -> str:
    users_count = int((await session.execute(select(func.count(User.id)))).scalar_one() or 0)
    referrals_count = int((await session.execute(select(func.count(Referral.id)))).scalar_one() or 0)
    qualified_count = int((await session.execute(
        select(func.count(Referral.id)).where(Referral.status == "qualified")
    )).scalar_one() or 0)
    pending_count = int((await session.execute(
        select(func.count(WithdrawalRequest.id)).where(
            WithdrawalRequest.status.in_(["pending", "awaiting_proof", "needs_review"])
        )
    )).scalar_one() or 0)
    total_uzs = int((await session.execute(
        select(func.coalesce(func.sum(WalletLedger.amount_minor), 0))
        .where(WalletLedger.currency == "UZS")
    )).scalar_one() or 0)
    return (
        "🛠 <b>ADMIN PANEL</b>\n\n"
        f"👥 Foydalanuvchilar: <b>{users_count}</b>\n"
        f"🔗 Jami referral: <b>{referrals_count}</b>\n"
        f"✅ Tasdiqlangan: <b>{qualified_count}</b>\n"
        f"💳 Kutilayotgan payout: <b>{pending_count}</b>\n"
        f"💵 Barcha UZS balanslar jami: <b>{total_uzs:,} so‘m</b>\n\n"
        "Kerakli boshqaruv bo‘limini tanlang."
    )



@router.message(Command("admin"))
async def admin_panel_handler(message: Message) -> None:
    if not message.from_user:
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            return
        text = await admin_summary_text(session)
    await message.answer(text, parse_mode="HTML", reply_markup=admin_dashboard_keyboard())


@router.callback_query(F.data == "admin:home")
async def admin_home_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        text = await admin_summary_text(session)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=admin_dashboard_keyboard()
        )


@router.callback_query(F.data == "admin:channels")
async def admin_channels_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        channels = await get_active_channels(session)
    lines = ["📢 <b>Majburiy obuna kanallari</b>", ""]
    if channels:
        lines.extend(f"{i}. {html.escape(channel.title)} (<code>{channel.chat_id}</code>)"
                     for i, channel in enumerate(channels, 1))
    else:
        lines.append("Hozircha faol kanal yo‘q.")
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "\n".join(lines), parse_mode="HTML",
            reply_markup=admin_channels_keyboard(channels),
        )


@router.callback_query(F.data == "admin:channel:add")
async def admin_channel_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
    await state.set_state(AdminInput.channel_chat_id)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "Kanalning @username yoki -100... ko‘rinishidagi ID raqamini yuboring. "
            "Bot o‘sha kanalda administrator va invite berish huquqiga ega bo‘lishi kerak."
        )


@router.message(AdminInput.channel_chat_id)
async def admin_channel_add_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
    raw = (message.text or "").strip()
    if not raw:
        await message.answer("Kanal username yoki ID yuboring.")
        return
    try:
        chat = await message.bot.get_chat(raw)
        bot_info = await message.bot.get_me()
        bot_member = await message.bot.get_chat_member(chat.id, bot_info.id)
        status = getattr(bot_member.status, "value", bot_member.status)
        can_invite = status == "creator" or (
            status == "administrator" and bool(getattr(bot_member, "can_invite_users", False))
        )
        if not can_invite:
            await message.answer("Bot bu kanalda administrator emas yoki invite berish huquqi yo‘q.")
            return
    except TelegramAPIError:
        await message.answer("Kanal topilmadi yoki bot kanalga kira olmaydi. ID/username ni tekshiring.")
        return

    async with AsyncSessionLocal() as session:
        existing = await session.execute(
            select(RequiredChannel).where(RequiredChannel.chat_id == str(chat.id))
        )
        channel = existing.scalar_one_or_none()
        if channel:
            channel.title = chat.title or chat.username or str(chat.id)
            channel.username = chat.username
            channel.is_active = True
        else:
            session.add(RequiredChannel(
                chat_id=str(chat.id),
                title=chat.title or chat.username or str(chat.id),
                username=chat.username,
                is_active=True,
            ))
        await session.commit()
        channels = await get_active_channels(session)
    await state.clear()
    await message.answer(
        f"✅ <b>{html.escape(chat.title or chat.username or str(chat.id))}</b> majburiy obuna ro‘yxatiga qo‘shildi.",
        parse_mode="HTML",
        reply_markup=admin_channels_keyboard(channels),
    )


@router.callback_query(F.data.startswith("admin:channel:remove:"))
async def admin_channel_remove(callback: CallbackQuery) -> None:
    raw_id = callback.data.rsplit(":", 1)[-1]
    if not raw_id.isdigit():
        await callback.answer("Noto‘g‘ri kanal ID.", show_alert=True)
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        channel = await session.get(RequiredChannel, int(raw_id))
        if channel:
            channel.is_active = False
            await session.commit()
        channels = await get_active_channels(session)
    await callback.answer("Kanal ro‘yxatdan chiqarildi.")
    if callback.message:
        await callback.message.edit_text(
            "📢 <b>Majburiy obuna kanallari</b>", parse_mode="HTML",
            reply_markup=admin_channels_keyboard(channels),
        )


@router.callback_query(F.data == "admin:admins")
async def admin_admins_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        result = await session.execute(select(BotAdmin).order_by(BotAdmin.id.asc()))
        admins = list(result.scalars().all())
    lines = ["👮 <b>Administratorlar ro‘yxati</b>", ""]
    if admins:
        lines.extend(
            f"• <code>{admin.telegram_id}</code> — {admin.role}"
            for admin in admins
        )
    else:
        lines.append("Administratorlar topilmadi.")
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "\n".join(lines), parse_mode="HTML",
            reply_markup=admin_list_keyboard(admins),
        )


@router.callback_query(F.data == "admin:admin:add")
async def admin_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_owner(session, callback.from_user.id):
            await callback.answer("Faqat asosiy egasi admin qo‘sha oladi.", show_alert=True)
            return
    await state.set_state(AdminInput.admin_telegram_id)
    await callback.answer()
    if callback.message:
        await callback.message.answer("Yangi administratorning raqamli Telegram ID sini yuboring.")


@router.message(AdminInput.admin_telegram_id)
async def admin_add_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    async with AsyncSessionLocal() as session:
        if not await is_owner(session, message.from_user.id):
            await state.clear()
            return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Faqat raqamli Telegram ID yuboring.")
        return
    telegram_id = int(raw)
    async with AsyncSessionLocal() as session:
        existing = await session.execute(
            select(BotAdmin).where(BotAdmin.telegram_id == telegram_id)
        )
        if existing.scalar_one_or_none():
            await message.answer("Bu foydalanuvchi allaqachon administrator.")
            await state.clear()
            return
        session.add(BotAdmin(
            telegram_id=telegram_id,
            role="admin",
            added_by=message.from_user.id,
        ))
        await session.commit()
        result = await session.execute(select(BotAdmin).order_by(BotAdmin.id.asc()))
        admins = list(result.scalars().all())
    await state.clear()
    await message.answer(
        "✅ Administrator qo‘shildi. Unga avtomatik xabar yuborilmadi.",
        reply_markup=admin_list_keyboard(admins),
    )


@router.callback_query(F.data.startswith("admin:admin:remove:"))
async def admin_remove_callback(callback: CallbackQuery) -> None:
    raw_id = callback.data.rsplit(":", 1)[-1]
    if not raw_id.isdigit():
        await callback.answer("Noto‘g‘ri Telegram ID.", show_alert=True)
        return
    async with AsyncSessionLocal() as session:
        if not await is_owner(session, callback.from_user.id):
            await callback.answer("Faqat asosiy egasi adminlarni o‘chira oladi.", show_alert=True)
            return
        result = await session.execute(
            select(BotAdmin).where(BotAdmin.telegram_id == int(raw_id))
        )
        admin = result.scalar_one_or_none()
        if admin is None:
            await callback.answer("Admin topilmadi.", show_alert=True)
            return
        if admin.role == "owner":
            await callback.answer("Asosiy egani bu yerdan o‘chirib bo‘lmaydi.", show_alert=True)
            return
        await session.delete(admin)
        await session.commit()
        result = await session.execute(select(BotAdmin).order_by(BotAdmin.id.asc()))
        admins = list(result.scalars().all())
    await callback.answer("Admin o‘chirildi.")
    if callback.message:
        await callback.message.edit_text(
            "👮 <b>Administratorlar ro‘yxati</b>", parse_mode="HTML",
            reply_markup=admin_list_keyboard(admins),
        )


async def build_admin_settings_text() -> str:
    settings = get_settings()
    async with AsyncSessionLocal() as session:
        reward = await get_int_setting(session, 'referral_reward_amount', settings.referral_reward_amount)
        threshold = await get_int_setting(session, 'withdrawal_threshold_uzs', settings.withdrawal_threshold_uzs)
        stars_per_withdrawal = await get_int_setting(session, 'stars_per_withdrawal', 100)
        stars_min_referrals = await get_int_setting(session, 'stars_min_referrals', 20)
        cash_enabled = await get_setting(session, 'cash_payout_enabled', '1') == '1'
        stars_enabled = await get_setting(session, 'stars_payout_enabled', '1') == '1'
        sub_enabled = await get_setting(session, 'subscription_enabled', '1')

    return (
        '💰 <b>Bonus va yechish sozlamalari</b>\n\n'
        f'Har bir tasdiqlangan referral: <b>{reward:,} so‘m</b>\n'
        f'Minimal yechish paketi: <b>{threshold:,} so‘m</b>\n'
        f'Pul yechish: <b>{"Yoqilgan" if cash_enabled else "O‘chirilgan"}</b>\n'
        f'Stars yechish: <b>{"Yoqilgan" if stars_enabled else "O‘chirilgan"}</b>\n'
        f'Stars paketi: <b>{stars_per_withdrawal} ⭐</b>\n'
        f'Stars uchun tasdiqlangan referral talabi: <b>{stars_min_referrals} ta</b>\n'
        f'Majburiy obuna: <b>{"Yoqilgan" if sub_enabled == "1" else "O‘chirilgan"}</b>\n\n'
        'ℹ️ Stars uchun foydalanuvchida belgilangan miqdordagi tasdiqlangan referral va minimal UZS balans bo‘lishi kerak. '
        'Har ikki to‘lov turi bir xil UZS hamyonidan yechiladi. Stars to‘lovi admin tomonidan qo‘lda bajariladi.'
    )



@router.callback_query(F.data == "admin:settings")
async def admin_settings_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
    text = await build_admin_settings_text()
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=admin_settings_keyboard()
        )


@router.callback_query(F.data == "admin:setting:cash_payout")
async def admin_toggle_cash_payout(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        old = await get_setting(session, "cash_payout_enabled", "1")
        new_value = "0" if old == "1" else "1"
        await set_setting(session, "cash_payout_enabled", new_value)
    text = await build_admin_settings_text()
    await callback.answer("Pul yechish sozlamasi yangilandi.")
    if callback.message:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=admin_settings_keyboard()
        )


@router.callback_query(F.data == "admin:setting:stars_payout")
async def admin_toggle_stars_payout(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        old = await get_setting(session, "stars_payout_enabled", "1")
        await set_setting(session, "stars_payout_enabled", "0" if old == "1" else "1")
    text = await build_admin_settings_text()
    await callback.answer("Stars orqali yechish sozlamasi yangilandi.")
    if callback.message:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=admin_settings_keyboard()
        )



@router.callback_query(F.data == "admin:setting:subscription")
async def admin_toggle_subscription(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        old = await get_setting(session, "subscription_enabled", "1")
        await set_setting(session, "subscription_enabled", "0" if old == "1" else "1")
    text = await build_admin_settings_text()
    await callback.answer("Majburiy obuna holati o‘zgartirildi.")
    if callback.message:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=admin_settings_keyboard()
        )


@router.callback_query(F.data == "admin:setting:referral")
async def admin_set_referral_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
    await state.set_state(AdminInput.referral_reward)
    await callback.answer()
    if callback.message:
        await callback.message.answer("Har bir tasdiqlangan referral uchun yangi bonusni so‘mda yuboring (masalan: 1500).")


@router.message(AdminInput.referral_reward)
async def admin_set_referral_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    raw = (message.text or "").replace(" ", "").replace(",", "")
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
        if not raw.isdigit() or not (1 <= int(raw) <= 100_000_000):
            await message.answer("1 dan 100 000 000 gacha bo‘lgan musbat so‘m miqdorini yuboring.")
            return
        await set_setting(session, "referral_reward_amount", raw)
    await state.clear()
    await message.answer(f"✅ Har bir tasdiqlangan referral bonusi <b>{int(raw):,} so‘m</b> qilib saqlandi.", parse_mode="HTML")


@router.callback_query(F.data == "admin:setting:stars_amount")
async def admin_set_stars_amount_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
    await state.set_state(AdminInput.stars_per_withdrawal)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "Minimal yechish paketi uchun Stars miqdorini yuboring. "
            "Masalan: 20 000 so‘m paket uchun 100 kiritsangiz, shu paket pul yoki 100 Stars sifatida yechiladi."
        )


@router.message(AdminInput.stars_per_withdrawal)
async def admin_set_stars_amount_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    raw = (message.text or "").replace(" ", "").replace(",", "")
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
        if not raw.isdigit() or not (1 <= int(raw) <= 100_000):
            await message.answer("1 dan 100 000 gacha butun Stars miqdorini yuboring.")
            return
        await set_setting(session, "stars_per_withdrawal", raw)
        threshold = await get_int_setting(
            session, 'withdrawal_threshold_uzs', get_settings().withdrawal_threshold_uzs
        )
    await state.clear()
    await message.answer(
        f"✅ Har bir <b>{threshold:,} so‘mlik</b> yechish paketi <b>{int(raw)} ⭐</b> qilib belgilandi. "
        "Bu koeffitsient foydalanuvchining yagona UZS balansiga qo‘llanadi.",
        parse_mode="HTML",
    )



@router.callback_query(F.data == "admin:setting:stars_min_referrals")
async def admin_set_stars_min_referrals_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
    await state.set_state(AdminInput.stars_min_referrals)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "100 Stars yechish imkoniyati ochilishi uchun kerak bo‘ladigan tasdiqlangan referral sonini yuboring. "
            "Mijoz talabi bo‘yicha 20 kiriting."
        )


@router.message(AdminInput.stars_min_referrals)
async def admin_set_stars_min_referrals_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    raw = (message.text or "").replace(" ", "").replace(",", "")
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
        if not raw.isdigit() or not (1 <= int(raw) <= 100_000):
            await message.answer("1 dan 100 000 gacha butun referral sonini yuboring.")
            return
        await set_setting(session, "stars_min_referrals", raw)
    await state.clear()
    await message.answer(
        f"✅ Stars yechish uchun talab <b>{int(raw)} ta tasdiqlangan referral</b> qilib saqlandi.",
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin:setting:threshold")
async def admin_set_threshold_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
    await state.set_state(AdminInput.withdrawal_threshold)
    await callback.answer()
    if callback.message:
        await callback.message.answer("Minimal pul yechish chegarasini so‘mda yuboring (masalan: 20000).")


@router.message(AdminInput.withdrawal_threshold)
async def admin_set_threshold_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    raw = (message.text or "").replace(" ", "").replace(",", "")
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
        if not raw.isdigit() or not (1 <= int(raw) <= 1_000_000_000):
            await message.answer("1 dan 1 000 000 000 gacha bo‘lgan musbat miqdor yuboring.")
            return
        await set_setting(session, "withdrawal_threshold_uzs", raw)
    await state.clear()
    await message.answer(f"✅ Minimal yechish chegarasi <b>{int(raw):,} so‘m</b> qilib saqlandi.", parse_mode="HTML")


@router.callback_query(F.data == 'admin:stats')
async def admin_stats_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer('Ruxsat yo‘q.', show_alert=True)
            return
        users_count = int((await session.execute(select(func.count(User.id)))).scalar_one() or 0)
        referrals_count = int((await session.execute(select(func.count(Referral.id)))).scalar_one() or 0)
        qualified_count = int((await session.execute(
            select(func.count(Referral.id)).where(Referral.status == 'qualified')
        )).scalar_one() or 0)
        pending_count = int((await session.execute(
            select(func.count(WithdrawalRequest.id)).where(
                WithdrawalRequest.status.in_(['pending', 'awaiting_proof', 'needs_review'])
            )
        )).scalar_one() or 0)
        total_uzs = int((await session.execute(
            select(func.coalesce(func.sum(WalletLedger.amount_minor), 0))
            .where(WalletLedger.currency == 'UZS')
        )).scalar_one() or 0)
    await callback.answer('Statistika yangilandi.')
    if callback.message:
        await callback.message.edit_text(
            '📊 <b>Bot statistikasi</b>\n\n'
            f'👥 Foydalanuvchilar: <b>{users_count}</b>\n'
            f'🔗 Jami referral: <b>{referrals_count}</b>\n'
            f'✅ Tasdiqlangan: <b>{qualified_count}</b>\n'
            f'💳 Kutilayotgan payout: <b>{pending_count}</b>\n'
            f'💵 UZS balanslar jami: <b>{total_uzs:,} so‘m</b>',
            parse_mode='HTML',
            reply_markup=admin_dashboard_keyboard(),
        )



@router.callback_query(F.data == "admin:referrals")
async def admin_referrals_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer("Ruxsat yo‘q.", show_alert=True)
            return
        result = await session.execute(
            select(Referral, User)
            .join(User, User.id == Referral.referred_user_id)
            .order_by(Referral.created_at.desc())
            .limit(25)
        )
        rows = result.all()
        test_rows = []
        if get_settings().app_env == "development" and await is_owner(session, callback.from_user.id):
            owner = await get_user_by_telegram_id(session, callback.from_user.id)
            if owner:
                test_result = await session.execute(
                    select(TestReferral)
                    .where(TestReferral.owner_user_id == owner.id)
                    .order_by(TestReferral.id.desc())
                    .limit(25)
                )
                test_rows = list(test_result.scalars().all())

    lines = ["🔗 <b>Oxirgi referral yozuvlari</b>", ""]
    if not rows and not test_rows:
        lines.append("Hozircha referral yo‘q.")
    for referral, invited_user in rows:
        status = "✅ Tasdiqlangan" if referral.status == "qualified" else "⏳ Kutilmoqda"
        phone_status = "✅ Telefon tasdiqlangan" if invited_user.phone_verified else "📱 Telefon kutilmoqda"
        username = f"@{html.escape(invited_user.username)}" if invited_user.username else "username yo‘q"
        lines.append(
            f"• <code>{invited_user.telegram_id}</code> — {username}\n"
            f"  Holat: <b>{status}</b> · {phone_status}"
        )
    if test_rows:
        lines.extend(["", f"🧪 <b>TEST yozuvlari: {len(test_rows)} ta ko‘rsatilmoqda</b>"])
        for item in test_rows:
            lines.append(
                f"• <code>{item.fake_telegram_id}</code> — @{html.escape(item.fake_username)}\n"
                "  Holat: <b>TEST · ✅ Tasdiqlangan</b>"
            )
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "\n".join(lines),
            parse_mode="HTML",
            reply_markup=admin_dashboard_keyboard(),
        )


@router.callback_query(F.data == 'admin:payouts')
async def admin_payouts_callback(callback: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer('Ruxsat yo‘q.', show_alert=True)
            return
        result = await session.execute(
            select(WithdrawalRequest, User)
            .join(User, User.id == WithdrawalRequest.user_id)
            .where(WithdrawalRequest.status.in_(['pending', 'awaiting_proof']))
            .order_by(WithdrawalRequest.created_at.asc())
            .limit(20)
        )
        rows = result.all()
    await callback.answer()
    if not rows:
        if callback.message:
            await callback.message.answer('✅ Hozircha kutilayotgan yechish so‘rovlari yo‘q.')
        return

    for request, user in rows:
        profile_link = f'<a href="tg://user?id={user.telegram_id}">Foydalanuvchi profilini ochish</a>'
        if request.payout_method == 'stars':
            method_text = f'{request.stars_amount} Telegram Stars'
            instruction = (
                'Telegram akkauntingizdan foydalanuvchiga Stars sovg‘asini yuboring. '
                'Keyin yuborilganini ko‘rsatuvchi skrinshotni shu botga rasm sifatida yuboring.'
            )
        else:
            method_text = f'{request.amount_uzs:,} so‘m'
            instruction = (
                'Foydalanuvchi bilan 📩 Aloqa orqali to‘lov usulini kelishing, pulni tashqi usulda yuboring, '
                'keyin to‘lov chekini shu botga yuboring.'
            )
        awaiting = request.status == 'awaiting_proof'
        if awaiting:
            instruction = 'So‘rov tasdiq rasmini kutmoqda. Davom ettirish uchun chek yoki Stars yuborilganini ko‘rsatuvchi rasm yuboring.'

        await callback.bot.send_message(
            callback.from_user.id,
            f'💳 <b>Yechish so‘rovi #{request.id}</b>\n'
            f'{profile_link}\n'
            f'Ism: {html.escape(user.first_name or "User")}\n'
            f'Telegram ID: <code>{user.telegram_id}</code>\n'
            f'Turi: <b>{method_text}</b>\n'
            f'Band qilingan balans: <b>{request.amount_uzs:,} so‘m</b>\n'
            f'Holat: <b>{request.status}</b>\n\n'
            + instruction,
            parse_mode='HTML',
            reply_markup=(
                admin_payout_proof_keyboard(request.id)
                if awaiting else admin_payout_keyboard(request.id)
            ),
        )



@router.message(Command('id'))
async def id_handler(message: Message) -> None:
    await message.answer(f'Sizning Telegram ID: <code>{message.from_user.id}</code>', parse_mode='HTML')


@router.message(Command('history'))
@router.message(F.text == '📜 Tarix')
async def history_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    if await require_subscription(message):
        return
    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
        if not user:
            await message.answer('Avval /start buyrug‘ini yuboring.')
            return
        result = await session.execute(
            select(WalletLedger)
            .where(WalletLedger.user_id == user.id)
            .order_by(WalletLedger.created_at.desc())
            .limit(10)
        )
        entries = result.scalars().all()

    if not entries:
        await message.answer('📜 Hozircha hisobingizda operatsiyalar yo‘q.', reply_markup=main_reply_keyboard())
        return

    labels = {
        'referral_reward': '✅ Referral bonusi',
        'withdrawal_reserved': '⏳ Pul yoki Stars yechish uchun band qilindi',
        'withdrawal_refund': '↩️ Balans qaytarildi',
    }
    lines = ['📜 <b>Oxirgi operatsiyalar</b>', '']
    for entry in entries:
        sign = '+' if entry.amount_minor > 0 else ''
        amount = f'{sign}{entry.amount_minor:,} so‘m'
        label = labels.get(entry.event_type, entry.event_type)
        lines.append(f'{label}: <b>{amount}</b>')
    await message.answer('\n'.join(lines), parse_mode='HTML', reply_markup=main_reply_keyboard())


@router.message(Command('help'))
async def help_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    if await require_subscription(message):
        return
    await message.answer(
        '<b>Botdan foydalanish</b>\n\n'
        '/start — boshlash\n/profile — shaxsiy kabinet\n'
        '/referral — taklif havolasi\n/balance — balans va yechish\n/help — yordam',
        parse_mode='HTML',
        reply_markup=main_reply_keyboard(),
    )


@router.callback_query(F.data == "subscription:check")
async def subscription_check_handler(callback: CallbackQuery) -> None:
    if await user_is_subscribed(callback.bot, callback.from_user.id):
        async with AsyncSessionLocal() as session:
            user = await get_user_by_telegram_id(session, callback.from_user.id)
            phone_verified = bool(user and user.phone_verified and user.phone_number)
        if callback.message:
            if phone_verified:
                await callback.message.edit_text(
                    "✅ <b>Ikkala tekshiruv ham bajarilgan.</b>",
                    parse_mode="HTML",
                    reply_markup=None,
                )
                await callback.message.answer("Asosiy menyu:", reply_markup=main_reply_keyboard())
                await qualify_referral_if_subscribed(callback.bot, callback.from_user.id)
            else:
                await callback.message.edit_text(
                    "✅ <b>Birinchi tekshiruv: kanal obunasi tasdiqlandi.</b>",
                    parse_mode="HTML",
                    reply_markup=None,
                )
                await callback.message.answer(
                    "📱 <b>Endi telefon raqamingizni tasdiqlang.</b>\n"
                    "Pastdagi tugma orqali o‘zingizning Telegram kontaktingizni ulashing. "
                    "Raqam tasdiqlash va suiiste’molni cheklash uchun bot bazasida saqlanadi.",
                    parse_mode="HTML",
                    reply_markup=contact_request_keyboard(),
                )
        await callback.answer("Obuna tasdiqlandi!")
    else:
        async with AsyncSessionLocal() as session:
            links = await issue_user_channel_invites(session, callback.bot, telegram_id=callback.from_user.id)
        if callback.message:
            await callback.message.edit_reply_markup(reply_markup=subscription_keyboard(links))
        await callback.answer("Hali barcha majburiy kanallarga obuna bo‘lmagansiz.", show_alert=True)



@router.message(F.text == '📩 Aloqa')
async def support_start_handler(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    if await require_subscription(message):
        return
    await state.clear()
    await state.set_state(SupportInput.user_message)
    await message.answer(
        '📩 <b>Admin bilan aloqa</b>\n\n'
        'Adminga yubormoqchi bo‘lgan bitta xabaringizni yuboring. '
        'Matn, rasm yoki hujjat yuborishingiz mumkin. Bot uni administratorlarga yetkazadi.\n\n'
        'Admin javobi ham shu bot orqali sizga keladi va suhbat davom etadi. Menyudan bo‘lim tanlasangiz '
        'yoki /cancel yuborsangiz, suhbatdan chiqasiz. Spamni cheklash uchun 15 soniyada bir xabar, '
        'bir soatda ko‘pi bilan 8 ta xabar yuborish mumkin.\n\n'
        'Karta raqami, PIN, CVV, amal qilish muddati yoki SMS-kodni bot chatiga yubormang; admin xavfsiz to‘lov usulini kelishadi.',
        parse_mode='HTML',
    )


@router.message(SupportInput.user_message)
async def support_user_message_handler(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        await state.clear()
        return
    if message.text and message.text.strip().lower() in {'/cancel', 'bekor qilish'}:
        await state.clear()
        await message.answer('Aloqa bekor qilindi.', reply_markup=main_reply_keyboard())
        return

    user_id = message.from_user.id
    now = time.monotonic()
    attempts = _support_message_times.setdefault(user_id, deque())
    while attempts and now - attempts[0] > 3600:
        attempts.popleft()
    if attempts and now - attempts[-1] < SUPPORT_COOLDOWN_SECONDS:
        await message.answer('⏳ Xabarlar orasida kamida 15 soniya kuting.')
        return
    if len(attempts) >= SUPPORT_MAX_MESSAGES_PER_HOUR:
        await message.answer('⛔ Bir soatlik aloqa limiti tugadi. Keyinroq qayta urinib ko‘ring.')
        return

    async with AsyncSessionLocal() as session:
        admin_ids = await get_admin_ids(session)
    if not admin_ids:
        await state.clear()
        await message.answer('Hozircha administratorlar bilan aloqa mavjud emas.')
        return

    username = f'@{message.from_user.username}' if message.from_user.username else 'username yo‘q'
    header = (
        '📩 <b>Yangi foydalanuvchi xabari</b>\n'
        f'Ism: {html.escape(message.from_user.full_name)}\n'
        f'Username: {html.escape(username)}\n'
        f'Telegram ID: <code>{user_id}</code>'
    )
    attempts.append(now)
    delivered = 0
    for admin_id in admin_ids:
        try:
            await message.bot.send_message(admin_id, header, parse_mode='HTML')
            await message.copy_to(
                chat_id=admin_id,
                reply_markup=admin_support_reply_keyboard(user_id),
            )
            delivered += 1
        except TelegramAPIError:
            logger.exception('Could not forward support message to admin %s', admin_id)

    if delivered:
        await message.answer(
            '✅ Xabaringiz adminga yuborildi. Suhbat shu yerda davom etadi. '
            'Chiqish uchun menyu bo‘limini tanlang yoki /cancel yuboring.',
            reply_markup=main_reply_keyboard(),
        )
    else:
        await state.clear()
        await message.answer('❌ Xabarni adminga yetkazib bo‘lmadi. Keyinroq qayta urinib ko‘ring.')


@router.callback_query(F.data.startswith('support:reply:'))
async def support_admin_reply_start(callback: CallbackQuery, state: FSMContext) -> None:
    raw_user_id = callback.data.rsplit(':', 1)[-1]
    if not raw_user_id.isdigit():
        await callback.answer('Foydalanuvchi ID noto‘g‘ri.', show_alert=True)
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer('Bu amal faqat administrator uchun.', show_alert=True)
            return
        user = await get_user_by_telegram_id(session, int(raw_user_id))
        if user is None:
            await callback.answer('Foydalanuvchi topilmadi.', show_alert=True)
            return
    await state.clear()
    await state.update_data(support_target_user_id=int(raw_user_id))
    await state.set_state(SupportInput.admin_reply)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            f'↩️ <b>{raw_user_id}</b> foydalanuvchisiga javob yuboring. '
            'Matn, rasm yoki hujjat yuborishingiz mumkin.',
            parse_mode='HTML',
        )


@router.message(SupportInput.admin_reply)
async def support_admin_reply_handler(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        await state.clear()
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
    data = await state.get_data()
    target_id = data.get('support_target_user_id')
    if not isinstance(target_id, int):
        await state.clear()
        await message.answer('Javob uchun foydalanuvchi topilmadi.')
        return
    try:
        await message.bot.send_message(target_id, '📩 <b>Admin javobi:</b>', parse_mode='HTML')
        await message.copy_to(chat_id=target_id)
    except TelegramAPIError:
        await message.answer('❌ Xabar foydalanuvchiga yetkazilmadi. U botni bloklagan bo‘lishi mumkin.')
        await state.clear()
        return
    await state.clear()
    await message.answer('✅ Javob foydalanuvchiga yuborildi.')


@router.message(Command('dev_clear_test_data'))
async def dev_clear_test_data_handler(message: Message) -> None:
    settings = get_settings()
    if settings.app_env != 'development' or not message.from_user:
        return
    async with AsyncSessionLocal() as session:
        if not await is_owner(session, message.from_user.id):
            return
        user = await get_user_by_telegram_id(session, message.from_user.id)
        if user is None:
            await message.answer('Owner foydalanuvchisi topilmadi.')
            return
        await session.execute(delete(TestWithdrawalRequest).where(TestWithdrawalRequest.owner_user_id == user.id))
        await session.execute(delete(TestWalletLedger).where(TestWalletLedger.owner_user_id == user.id))
        await session.execute(delete(TestReferral).where(TestReferral.owner_user_id == user.id))
        await session.commit()
    await message.answer('🧹 TEST ma’lumotlari tozalandi. Haqiqiy foydalanuvchilar va haqiqiy balans o‘zgarmadi.')

@router.callback_query(F.data == 'test_payout:money')
async def test_payout_request_handler(callback: CallbackQuery) -> None:
    settings = get_settings()
    if settings.app_env != 'development':
        await callback.answer('Test payout faqat development muhitida ishlaydi.', show_alert=True)
        return
    async with AsyncSessionLocal() as session:
        if not await is_owner(session, callback.from_user.id):
            await callback.answer('Bu test faqat loyiha egasi uchun.', show_alert=True)
            return
        user = await get_user_by_telegram_id(session, callback.from_user.id)
        if user is None:
            await callback.answer('Avval /start yuboring.', show_alert=True)
            return
        threshold = await get_int_setting(
            session, 'withdrawal_threshold_uzs', settings.withdrawal_threshold_uzs
        )
        balance = await get_test_balance(session, user.id)
        if balance < threshold:
            await callback.answer('TEST balans yetarli emas.', show_alert=True)
            return
        pending = await session.execute(
            select(TestWithdrawalRequest).where(
                TestWithdrawalRequest.owner_user_id == user.id,
                TestWithdrawalRequest.status == 'pending',
            )
        )
        if pending.scalars().first():
            await callback.answer('Test payout so‘rovi allaqachon kutilmoqda.', show_alert=True)
            return
        request = TestWithdrawalRequest(
            owner_user_id=user.id, amount_uzs=threshold, status='pending'
        )
        session.add(request)
        await session.flush()
        session.add(TestWalletLedger(
            owner_user_id=user.id, amount_minor=-threshold, currency='UZS',
            event_type='test_withdrawal_reserved',
            reference=f'test-withdrawal:{request.id}',
        ))
        await session.commit()
        request_id = request.id
    await callback.answer('Test so‘rov yaratildi.')
    if callback.message:
        await callback.message.answer(
            f'🧪 <b>TEST payout #{request_id}</b>\n'
            f'Summa: <b>{threshold:,} so‘m</b>\n'
            'Bu faqat test jarayoni. Hech qanday haqiqiy pul o‘tkazilmaydi.\n'
            'Quyidagi tugmalar bilan admin tasdiqlash/rad etish oqimini tekshiring.',
            parse_mode='HTML',
            reply_markup=test_payout_admin_keyboard(request_id),
        )


@router.callback_query(F.data.startswith('test_payout_admin:'))
async def test_admin_payout_handler(callback: CallbackQuery) -> None:
    settings = get_settings()
    if settings.app_env != 'development':
        await callback.answer('Test payout development muhitida o‘chirilgan.', show_alert=True)
        return
    if not (callback.data or '').rsplit(':', 1)[-1].isdigit():
        await callback.answer('Test so‘rov ID noto‘g‘ri.', show_alert=True)
        return
    _, action, raw_id = callback.data.split(':', 2)
    if action not in {'approve', 'reject'}:
        await callback.answer('Noto‘g‘ri test amal.', show_alert=True)
        return
    async with AsyncSessionLocal() as session:
        if not await is_owner(session, callback.from_user.id):
            await callback.answer('Faqat Owner test payoutni boshqaradi.', show_alert=True)
            return
        request = await session.get(TestWithdrawalRequest, int(raw_id))
        if not request or request.status != 'pending':
            await callback.answer('Test so‘rov topilmadi yoki ko‘rib chiqilgan.', show_alert=True)
            return
        if action == 'approve':
            request.status = 'paid_test'
            result_text = '✅ TEST so‘rov tasdiqlandi. Haqiqiy pul o‘tkazilmadi.'
        else:
            request.status = 'rejected_test'
            session.add(TestWalletLedger(
                owner_user_id=request.owner_user_id, amount_minor=request.amount_uzs,
                currency='UZS', event_type='test_withdrawal_refund',
                reference=f'test-withdrawal-refund:{request.id}',
            ))
            result_text = '↩️ TEST so‘rov rad etildi. Test summasi TEST balansga qaytarildi.'
        request.processed_at = datetime.now(UTC)
        await session.commit()
    await callback.answer('Test holati yangilandi.')
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer(result_text)

@router.callback_query(F.data.startswith('payout:'))
async def payout_request_handler(callback: CallbackQuery) -> None:
    settings = get_settings()
    method = callback.data.split(':', 1)[1]
    if method not in {'money', 'stars'}:
        await callback.answer('Noto‘g‘ri yechish turi.', show_alert=True)
        return

    async with AsyncSessionLocal() as session:
        current_admin_ids = await get_admin_ids(session)
        cash_enabled = await get_setting(session, 'cash_payout_enabled', '1') == '1'
        stars_enabled = await get_setting(session, 'stars_payout_enabled', '1') == '1'
        stars_per_withdrawal = await get_int_setting(session, 'stars_per_withdrawal', 100)
        stars_min_referrals = await get_int_setting(session, 'stars_min_referrals', 20)

    if not current_admin_ids:
        await callback.answer('Payout administratori sozlanmagan.', show_alert=True)
        return
    if callback.from_user.id not in current_admin_ids and not await user_is_subscribed(callback.bot, callback.from_user.id):
        await callback.answer('Avval majburiy kanallarga obuna bo‘ling.', show_alert=True)
        return
    if method == 'money' and not cash_enabled:
        await callback.answer('Pul yechish vaqtincha o‘chirilgan.', show_alert=True)
        return
    if method == 'stars' and not stars_enabled:
        await callback.answer('Stars orqali yechish hozircha o‘chirilgan.', show_alert=True)
        return

    async with AsyncSessionLocal() as session:
        user = await get_user_by_telegram_id(session, callback.from_user.id)
        if not user:
            await callback.answer('Avval /start yuboring.', show_alert=True)
            return
        if callback.from_user.id not in current_admin_ids and (
            not user.phone_verified or not user.phone_number
        ):
            await callback.answer(
                'Avval Telegram kontaktingizni ulashib telefon raqamingizni tasdiqlang.',
                show_alert=True,
            )
            return

        verified_referrals = await get_verified_referral_count(session, user.id)
        if method == 'stars' and verified_referrals < stars_min_referrals:
            await callback.answer(
                f'Stars yechish uchun kamida {stars_min_referrals} ta tasdiqlangan referral kerak. '
                f'Sizda hozir {verified_referrals} ta.',
                show_alert=True,
            )
            return

        amount_to_reserve = await get_int_setting(
            session, 'withdrawal_threshold_uzs', settings.withdrawal_threshold_uzs
        )
        balance = await get_balance(session, user.id)
        if amount_to_reserve <= 0 or balance < amount_to_reserve:
            await callback.answer(
                'Yagona UZS balansingiz yechish chegarasiga yetmagan.',
                show_alert=True,
            )
            return

        pending = await session.execute(
            select(WithdrawalRequest.id).where(
                WithdrawalRequest.user_id == user.id,
                WithdrawalRequest.status.in_(
                    ['pending', 'processing', 'awaiting_proof', 'needs_review']
                ),
            )
        )
        if pending.scalar_one_or_none() is not None:
            await callback.answer(
                'Sizda allaqachon ko‘rib chiqilayotgan yechish so‘rovi bor.',
                show_alert=True,
            )
            return

        request = WithdrawalRequest(
            user_id=user.id,
            payout_method=method,
            amount_uzs=amount_to_reserve,
            stars_amount=stars_per_withdrawal if method == 'stars' else 0,
            status='pending',
        )
        session.add(request)
        await session.flush()
        session.add(WalletLedger(
            user_id=user.id,
            amount_minor=-amount_to_reserve,
            currency='UZS',
            event_type='withdrawal_reserved',
            reference=f'withdrawal:{request.id}',
        ))
        await session.commit()
        request_id = request.id
        username = f'@{user.username}' if user.username else 'username yo‘q'
        first_name = user.first_name or 'User'

    if method == 'money':
        user_text = (
            f'✅ <b>Pul yechish so‘rovingiz qabul qilindi.</b>\n\n'
            f'Summa: <b>{amount_to_reserve:,} so‘m</b>\n'
            f'So‘rov raqami: <code>#{request_id}</code>\n\n'
            'Admin 📩 Aloqa orqali to‘lov usulini kelishadi. Tashqi to‘lov bajarilgach, admin chek rasmini bot orqali sizga yuboradi. '
            'Karta PIN, CVV yoki SMS-kodini hech qachon yubormang.'
        )
        admin_text = (
            f'💵 <b>Yangi pul yechish so‘rovi #{request_id}</b>\n'
            f'Foydalanuvchi: <a href="tg://user?id={callback.from_user.id}">{html.escape(first_name)}</a> '
            f'({html.escape(username)})\n'
            f'Telegram ID: <code>{callback.from_user.id}</code>\n'
            f'Summa: <b>{amount_to_reserve:,} so‘m</b>\n\n'
            'To‘lovni tashqi usulda yuboring. Keyin «To‘lov bajarildi — chek yuborish» tugmasini bosing va chek rasmini yuboring.'
        )
    else:
        user_text = (
            f'✅ <b>Stars yechish so‘rovingiz qabul qilindi.</b>\n\n'
            f'Yechiladigan balans: <b>{amount_to_reserve:,} so‘m</b>\n'
            f'Olinadigan miqdor: <b>{stars_per_withdrawal} ⭐</b>\n'
            f'So‘rov raqami: <code>#{request_id}</code>\n\n'
            'Admin Telegram orqali Stars sovg‘asini yuboradi va yuborilganini tasdiqlovchi rasmni bot orqali sizga jo‘natadi.'
        )
        admin_text = (
            f'⭐ <b>Yangi Stars yechish so‘rovi #{request_id}</b>\n'
            f'Foydalanuvchi: <a href="tg://user?id={callback.from_user.id}">{html.escape(first_name)}</a> '
            f'({html.escape(username)})\n'
            f'Telegram ID: <code>{callback.from_user.id}</code>\n'
            f'Band qilingan balans: <b>{amount_to_reserve:,} so‘m</b>\n'
            f'Yuborilishi kerak: <b>{stars_per_withdrawal} ⭐</b>\n\n'
            'Stars sovg‘asini adminning Telegram akkauntidan yuboring. So‘ng «To‘lov bajarildi — chek yuborish» tugmasi orqali skrinshotni botga yuklang.'
        )

    if callback.message:
        await callback.message.answer(user_text, parse_mode='HTML')
    await callback.answer('So‘rov yuborildi.')
    for admin_id in current_admin_ids:
        try:
            await callback.bot.send_message(
                admin_id,
                admin_text,
                parse_mode='HTML',
                reply_markup=admin_payout_keyboard(request_id),
            )
        except TelegramAPIError:
            logger.exception('Could not notify payout admin %s', admin_id)



@router.callback_query(F.data.startswith('admin_payout:'))
async def admin_payout_handler(callback: CallbackQuery, state: FSMContext) -> None:
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, callback.from_user.id):
            await callback.answer('Bu amal faqat administrator uchun.', show_alert=True)
            return

    parts = (callback.data or '').split(':', 2)
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer('Noto‘g‘ri so‘rov.', show_alert=True)
        return
    _, action, raw_id = parts
    if action not in {'approve', 'proof', 'reject'}:
        await callback.answer('Noto‘g‘ri amal.', show_alert=True)
        return
    request_id = int(raw_id)

    if action in {'approve', 'proof'}:
        async with AsyncSessionLocal() as session:
            request = await session.get(WithdrawalRequest, request_id)
            if request is None:
                await callback.answer('So‘rov topilmadi.', show_alert=True)
                return
            if action == 'approve':
                if request.status != 'pending':
                    await callback.answer('So‘rov allaqachon ko‘rib chiqilmoqda.', show_alert=True)
                    return
                request.status = 'awaiting_proof'
                await session.commit()
            elif request.status != 'awaiting_proof':
                await callback.answer('Bu so‘rov tasdiq rasmini kutmayapti.', show_alert=True)
                return

            user = await session.get(User, request.user_id)
            if user is None:
                await callback.answer('Foydalanuvchi topilmadi.', show_alert=True)
                return
            payout_method = request.payout_method
            amount_uzs = request.amount_uzs
            stars_amount = request.stars_amount
            target_user_id = user.telegram_id

        await state.clear()
        await state.update_data(
            payout_request_id=request_id,
            payout_target_user_id=target_user_id,
            payout_method=payout_method,
            payout_amount_uzs=amount_uzs,
            payout_stars_amount=stars_amount,
        )
        await state.set_state(AdminInput.payout_proof)
        await callback.answer('Rasm kutilmoqda.')
        if callback.message:
            if payout_method == 'stars':
                await callback.message.answer(
                    f'⭐ <b>Stars so‘rovi #{request_id}</b>\n'
                    f'{stars_amount} Stars sovg‘asini Telegram akkauntingizdan foydalanuvchiga yuborganingizdan keyin, '
                    'yuborilganini ko‘rsatuvchi skrinshotni shu yerga rasm sifatida yuboring.\n\n'
                    'Bot Stars’ni o‘zi jo‘nata olmaydi; u faqat tasdiq rasmini foydalanuvchiga yetkazadi. Bekor qilish: /cancel',
                    parse_mode='HTML',
                )
            else:
                await callback.message.answer(
                    f'💵 <b>Pul yechish #{request_id}</b>\n'
                    f'{amount_uzs:,} so‘mni tashqi usulda o‘tkazganingizdan keyin, to‘lov chekini rasm sifatida yuboring.\n\n'
                    'Rasm foydalanuvchiga yetkazilgach so‘rov to‘langan deb belgilanadi. Bekor qilish: /cancel',
                    parse_mode='HTML',
                )
        return

    # Reject a request waiting for processing or proof upload.
    async with AsyncSessionLocal() as session:
        request = await session.get(WithdrawalRequest, request_id)
        if request is None or request.status not in {'pending', 'awaiting_proof'}:
            await callback.answer('So‘rov topilmadi yoki allaqachon yakunlangan.', show_alert=True)
            return
        request.status = 'rejected'
        request.processed_at = datetime.now(UTC)
        reserved = await session.execute(
            select(WalletLedger.id).where(
                WalletLedger.reference == f'withdrawal:{request.id}'
            )
        )
        refunded = await session.execute(
            select(WalletLedger.id).where(
                WalletLedger.reference == f'withdrawal-refund:{request.id}'
            )
        )
        if reserved.scalar_one_or_none() is not None and refunded.scalar_one_or_none() is None:
            session.add(WalletLedger(
                user_id=request.user_id,
                amount_minor=request.amount_uzs,
                currency='UZS',
                event_type='withdrawal_refund',
                reference=f'withdrawal-refund:{request.id}',
            ))
        user = await session.get(User, request.user_id)
        target_user_id = user.telegram_id if user else None
        await session.commit()

    await callback.answer('So‘rov rad etildi, band qilingan so‘m qaytarildi.')
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
    if target_user_id:
        try:
            await callback.bot.send_message(
                target_user_id,
                '❌ Yechish so‘rovingiz rad etildi. Band qilingan so‘m balansingizga qaytarildi.',
            )
        except TelegramAPIError:
            logger.warning('Could not notify rejected payout user %s', target_user_id)


@router.message(AdminInput.payout_proof, Command('cancel'))
async def cancel_payout_proof_handler(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        await state.clear()
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return
    # Keep the request in awaiting_proof so its UZS amount stays reserved.
    # The admin can resume the upload later from /admin -> Payout so‘rovlari.
    await state.clear()
    await message.answer(
        'Rasm yuborish pauza qilindi. So‘rov ochiq va balans band holatda qoldi. '
        'Davom ettirish uchun /admin → Payout so‘rovlari bo‘limidan qayta oching.'
    )



@router.message(AdminInput.payout_proof)
async def receive_payout_proof_handler(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        await state.clear()
        return
    async with AsyncSessionLocal() as session:
        if not await is_admin(session, message.from_user.id):
            await state.clear()
            return

    if not message.photo:
        await message.answer('Iltimos, chek yoki Stars yuborilganini tasdiqlovchi skrinshotni rasm sifatida yuboring. Bekor qilish: /cancel')
        return

    data = await state.get_data()
    request_id = data.get('payout_request_id')
    if not isinstance(request_id, int):
        await state.clear()
        await message.answer('Yechish so‘rovi topilmadi. Admin paneldan qayta oching.')
        return

    file_id = message.photo[-1].file_id
    async with AsyncSessionLocal() as session:
        request = await session.get(WithdrawalRequest, request_id)
        if request is None or request.status != 'awaiting_proof':
            await state.clear()
            await message.answer('Bu so‘rov endi tasdiq rasmini kutmayapti.')
            return
        existing_proof = await session.execute(
            select(PayoutProof.id).where(
                PayoutProof.withdrawal_request_id == request_id
            )
        )
        if existing_proof.scalar_one_or_none() is not None:
            await state.clear()
            await message.answer('Bu so‘rov uchun tasdiq rasmi avval yuborilgan.')
            return
        user = await session.get(User, request.user_id)
        if user is None:
            await message.answer('Foydalanuvchi topilmadi.')
            return

        if request.payout_method == 'stars':
            proof_caption = (
                f'✅ <b>Stars to‘lovi bajarildi.</b>\n'
                f'So‘rov: #{request.id}\n'
                f'Yuborilgan miqdor: {request.stars_amount} ⭐\n'
                f'Band qilingan balans: {request.amount_uzs:,} so‘m'
            )
        else:
            proof_caption = (
                f'✅ <b>Pul yechish to‘lovi bajarildi.</b>\n'
                f'So‘rov: #{request.id}\n'
                f'Summa: {request.amount_uzs:,} so‘m'
            )
        if message.caption:
            proof_caption += f'\nIzoh: {html.escape(message.caption[:400])}'

        try:
            await message.bot.send_photo(
                chat_id=user.telegram_id,
                photo=file_id,
                caption=proof_caption,
                parse_mode='HTML',
            )
        except TelegramAPIError:
            logger.exception('Could not deliver payout proof to user %s', user.telegram_id)
            await message.answer('Rasm foydalanuvchiga yetkazilmadi. So‘rov ochiq qoldi; qayta urinib ko‘ring.')
            return

        session.add(PayoutProof(
            withdrawal_request_id=request_id,
            admin_telegram_id=message.from_user.id,
            telegram_file_id=file_id,
            media_type='photo',
            caption=message.caption[:1000] if message.caption else None,
        ))
        request.status = 'paid'
        request.processed_at = datetime.now(UTC)
        await session.commit()

    await state.clear()
    await message.answer(
        f'✅ Tasdiq rasmi foydalanuvchiga yuborildi. Yechish so‘rovi #{request_id} <b>paid</b> holatiga o‘tkazildi.',
        parse_mode='HTML',
    )





async def process_channel_invite_join(bot, chat_id: int, invite_value: str, telegram_id: int) -> None:
    async with AsyncSessionLocal() as session:
        invite_result = await session.execute(
            select(ChannelInvite).where(ChannelInvite.invite_link == invite_value)
        )
        channel_invite = invite_result.scalar_one_or_none()
        if (
            not channel_invite
            or channel_invite.status not in {"active", "joined"}
            or channel_invite.channel_id != str(chat_id)
            or channel_invite.target_telegram_id != telegram_id
        ):
            return
        channel_invite.status = "joined"
        channel_invite.joined_at = datetime.now(UTC)
        await session.commit()

    try:
        await bot.revoke_chat_invite_link(chat_id=chat_id, invite_link=invite_value)
    except TelegramAPIError:
        logger.warning("Joined channel invite link could not be revoked.")

    # Credit only after the user belongs to every active required channel.
    await qualify_referral_if_subscribed(bot, telegram_id)

@router.chat_join_request()
async def channel_join_request_handler(event: ChatJoinRequest) -> None:
    if not event.invite_link:
        return
    invite_value = event.invite_link.invite_link
    valid = False

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(ChannelInvite).where(ChannelInvite.invite_link == invite_value)
        )
        invite = result.scalar_one_or_none()
        valid = bool(
            invite
            and invite.status == 'active'
            and invite.channel_id == str(event.chat.id)
            and invite.target_telegram_id == event.from_user.id
        )
        if invite and invite.status == 'active' and not valid:
            invite.status = 'revoked'
            await session.commit()

    if not valid:
        try:
            await event.bot.decline_chat_join_request(
                chat_id=event.chat.id,
                user_id=event.from_user.id,
            )
        except TelegramAPIError:
            logger.warning('Could not decline invalid channel join request.')
        try:
            await event.bot.revoke_chat_invite_link(
                chat_id=event.chat.id,
                invite_link=invite_value,
            )
        except TelegramAPIError:
            pass
        return

    try:
        await event.bot.approve_chat_join_request(
            chat_id=event.chat.id,
            user_id=event.from_user.id,
        )
    except TelegramAPIError:
        logger.exception('Could not approve channel join request.')
        try:
            await event.bot.send_message(
                event.from_user.id,
                'Kanalga qo‘shilish so‘rovi tasdiqlanmadi. Bot administratoriga murojaat qiling.',
            )
        except TelegramAPIError:
            pass
        return

    await process_channel_invite_join(
        event.bot,
        event.chat.id,
        invite_value,
        event.from_user.id,
    )
    if await user_is_subscribed(event.bot, event.from_user.id):
        try:
            await event.bot.send_message(
                event.from_user.id,
                "✅ <b>Barcha majburiy kanallarga obuna tasdiqlandi!</b>\nEndi Telegram kontaktingizni ulashing.",
                parse_mode="HTML",
                reply_markup=contact_request_keyboard(),
            )
        except TelegramAPIError:
            logger.warning("Could not send post-subscription confirmation.")
    else:
        async with AsyncSessionLocal() as session:
            links = await issue_user_channel_invites(
                session, event.bot, telegram_id=event.from_user.id
            )
        try:
            await event.bot.send_message(
                event.from_user.id,
                "✅ Bitta kanalga obuna tasdiqlandi. Qolgan majburiy kanallarga ham qo‘shiling.",
                reply_markup=subscription_keyboard(links),
            )
        except TelegramAPIError:
            logger.warning("Could not send remaining required-channel links.")


@router.chat_member()
async def channel_member_handler(event: ChatMemberUpdated) -> None:
    if not event.invite_link:
        return
    new_member = event.new_chat_member
    status = getattr(new_member.status, 'value', new_member.status)
    is_member = status in {'member', 'administrator', 'creator'} or (
        status == 'restricted' and bool(getattr(new_member, 'is_member', False))
    )
    if not is_member:
        return
    await process_channel_invite_join(
        event.bot,
        event.chat.id,
        event.invite_link.invite_link,
        new_member.user.id,
    )
