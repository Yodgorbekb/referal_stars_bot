import secrets
import string

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Referral, User

ALPHABET = string.ascii_lowercase + string.digits

def new_referral_code(length: int = 10) -> str:
    return ''.join(secrets.choice(ALPHABET) for _ in range(length))

async def get_or_create_user(session: AsyncSession, *, telegram_id: int, username: str | None, first_name: str | None, referral_code: str | None = None) -> tuple[User, bool]:
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    user = result.scalar_one_or_none()
    if user:
        return user, False
    inviter = None
    if referral_code:
        result = await session.execute(select(User).where(User.referral_code == referral_code))
        candidate = result.scalar_one_or_none()
        if candidate and candidate.telegram_id != telegram_id:
            inviter = candidate
    user = User(telegram_id=telegram_id, username=username, first_name=first_name, referral_code=new_referral_code(), referred_by_id=inviter.id if inviter else None)
    session.add(user)
    await session.flush()
    if inviter:
        session.add(Referral(inviter_user_id=inviter.id, referred_user_id=user.id))
    await session.commit()
    await session.refresh(user)
    return user, True
