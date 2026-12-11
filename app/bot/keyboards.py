from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)


def contact_request_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[
            KeyboardButton(
                text='📱 Telefon raqamni ulashish',
                request_contact=True,
                style='success',
            )
        ]],
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder='Telegram kontaktingizni ulashing',
    )


def main_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text='👤 Kabinet', style='primary'),
                KeyboardButton(text='🔗 Taklif qilish', style='success'),
            ],
            [
                KeyboardButton(text='💰 Balans', style='success'),
                KeyboardButton(text='📜 Tarix', style='primary'),
            ],
            [
                KeyboardButton(text='📩 Aloqa', style='primary'),
            ],
        ],
        resize_keyboard=True,
        input_field_placeholder='Kerakli bo‘limni tanlang',
    )


def subscription_keyboard(channels: list[tuple[str, str]] | str | None) -> InlineKeyboardMarkup:
    rows = []
    if isinstance(channels, str):
        channels = [("Kanalga qo‘shilish", channels)]
    for title, join_url in channels or []:
        rows.append([
            InlineKeyboardButton(text=f"📢 {title[:45]}", url=join_url)
        ])
    rows.append([
        InlineKeyboardButton(
            text="✅ Obunani tekshirish",
            callback_data="subscription:check",
        )
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payout_options_keyboard(
    cash_amount_uzs: int | None = None,
    stars_amount: int | None = None,
    test_amount_uzs: int | None = None,
) -> InlineKeyboardMarkup:
    rows = []
    if cash_amount_uzs is not None:
        rows.append([InlineKeyboardButton(
            text=f"💵 {cash_amount_uzs:,} so‘m — pul yechish",
            callback_data="payout:money",
        )])
    if stars_amount is not None and stars_amount > 0:
        rows.append([InlineKeyboardButton(
            text=f"⭐ {stars_amount} Stars — yechish",
            callback_data="payout:stars",
        )])
    if test_amount_uzs is not None:
        rows.append([InlineKeyboardButton(
            text=f"🧪 TEST: {test_amount_uzs:,} so‘m yechishni sinash",
            callback_data="test_payout:money",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def test_payout_admin_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ TEST: tasdiqlash",
            callback_data=f"test_payout_admin:approve:{request_id}",
        ),
        InlineKeyboardButton(
            text="↩️ TEST: rad etish",
            callback_data=f"test_payout_admin:reject:{request_id}",
        ),
    ]])


def admin_support_reply_keyboard(user_telegram_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text='↩️ Foydalanuvchiga javob berish',
            callback_data=f'support:reply:{user_telegram_id}',
        )
    ]])


def admin_payout_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text='✅ To‘lov bajarildi — chek yuborish', callback_data=f'admin_payout:approve:{request_id}'),
        InlineKeyboardButton(text='❌ Rad etish', callback_data=f'admin_payout:reject:{request_id}'),
    ]])


def admin_payout_proof_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text='📷 Chek / tasdiq rasmini yuborish', callback_data=f'admin_payout:proof:{request_id}'),
        InlineKeyboardButton(text='❌ Rad etish', callback_data=f'admin_payout:reject:{request_id}'),
    ]])


def admin_dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Statistika", callback_data="admin:stats")],
        [InlineKeyboardButton(text="🔗 Referral ro‘yxati", callback_data="admin:referrals")],
        [InlineKeyboardButton(text="💳 Payout so‘rovlari", callback_data="admin:payouts")],
        [InlineKeyboardButton(text="📢 Majburiy obuna kanallari", callback_data="admin:channels")],
        [InlineKeyboardButton(text="👮 Adminlar ro‘yxati", callback_data="admin:admins")],
        [InlineKeyboardButton(text="💰 Bonus va limitlar", callback_data="admin:settings")],
    ])


def admin_channels_keyboard(channels) -> InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        rows.append([InlineKeyboardButton(
            text=f"❌ {channel.title[:40]}",
            callback_data=f"admin:channel:remove:{channel.id}",
        )])
    rows.append([InlineKeyboardButton(text="➕ Kanal qo‘shish", callback_data="admin:channel:add")])
    rows.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_list_keyboard(admins) -> InlineKeyboardMarkup:
    rows = []
    for admin in admins:
        if admin.role == "owner":
            rows.append([InlineKeyboardButton(
                text=f"👑 {admin.telegram_id} (Owner)",
                callback_data="admin:home",
            )])
        else:
            rows.append([InlineKeyboardButton(
                text=f"🗑 {admin.telegram_id}",
                callback_data=f"admin:admin:remove:{admin.telegram_id}",
            )])
    rows.append([InlineKeyboardButton(text="➕ Admin qo‘shish", callback_data="admin:admin:add")])
    rows.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Referral bonusi (so‘m)", callback_data="admin:setting:referral")],
        [InlineKeyboardButton(text="✏️ Minimal yechish paketi", callback_data="admin:setting:threshold")],
        [InlineKeyboardButton(text="💵 Pul yechishni yoqish/o‘chirish", callback_data="admin:setting:cash_payout")],
        [InlineKeyboardButton(text="⭐ Stars yechishni yoqish/o‘chirish", callback_data="admin:setting:stars_payout")],
        [InlineKeyboardButton(text="⭐ Stars miqdori (masalan, 100)", callback_data="admin:setting:stars_amount")],
        [InlineKeyboardButton(text="👥 Stars uchun referral talabi (masalan, 20)", callback_data="admin:setting:stars_min_referrals")],
        [InlineKeyboardButton(text="🔒 Majburiy obunani yoqish/o‘chirish", callback_data="admin:setting:subscription")],
        [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")],
    ])


def start_inline_keyboard(channel_url: str | None = None) -> InlineKeyboardMarkup | None:
    if not channel_url:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text='📢 Kanalga qo‘shilish', url=channel_url)
    ]])
