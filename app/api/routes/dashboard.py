from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select

from app.api.auth import telegram_user
from app.config import get_settings
from app.db.models import Referral, User, WalletLedger
from app.db.session import AsyncSessionLocal
from app.services.runtime_settings import get_int_setting, get_setting

router = APIRouter(prefix='/api', tags=['dashboard'])

@router.get('/dashboard')
async def dashboard(user_data: dict = Depends(telegram_user)):  # noqa: B008
    settings = get_settings()
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.telegram_id == user_data['id']))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail='User is not registered. Send /start to the bot first.')
        total_result = await session.execute(select(func.count(Referral.id)).where(Referral.inviter_user_id == user.id))
        qualified_result = await session.execute(select(func.count(Referral.id)).where(Referral.inviter_user_id == user.id, Referral.status == 'qualified'))
        balance_result = await session.execute(
            select(func.coalesce(func.sum(WalletLedger.amount_minor), 0)).where(
                WalletLedger.user_id == user.id,
                WalletLedger.currency == 'UZS',
            )
        )
        total = int(total_result.scalar_one() or 0)
        qualified = int(qualified_result.scalar_one() or 0)
        balance = int(balance_result.scalar_one() or 0)
        reward_uzs = await get_int_setting(
            session, 'referral_reward_amount', settings.referral_reward_amount
        )
        withdrawal_threshold = await get_int_setting(
            session, 'withdrawal_threshold_uzs', settings.withdrawal_threshold_uzs
        )
        stars_per_withdrawal = await get_int_setting(
            session, 'stars_per_withdrawal', 100
        )
        stars_enabled = await get_setting(session, 'stars_payout_enabled', '1') == '1'
        stars_equivalent = (
            round((balance * stars_per_withdrawal) / withdrawal_threshold, 3)
            if withdrawal_threshold > 0 else 0
        )
    username = settings.bot_username.lstrip('@')
    link = f'https://t.me/{username}?start=ref_{user.referral_code}' if username else None
    return {
        'first_name': user.first_name,
        'referral_code': user.referral_code,
        'referral_link': link,
        'total_referrals': total,
        'qualified_referrals': qualified,
        'balance_uzs': balance,
        'stars_equivalent': stars_equivalent,
        'reward_per_referral_uzs': reward_uzs,
        'withdrawal_threshold_uzs': withdrawal_threshold,
        'stars_per_withdrawal': stars_per_withdrawal,
        'stars_payout_enabled': stars_enabled,
    }
