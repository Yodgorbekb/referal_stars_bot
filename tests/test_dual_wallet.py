import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot import handlers
from app.bot.keyboards import admin_settings_keyboard, payout_options_keyboard
from app.db.base import Base
from app.db.models import (
    BotSetting,
    PayoutProof,
    Referral,
    User,
    WalletLedger,
    WithdrawalRequest,
)


class FakeBot:
    async def send_message(self, *args, **kwargs):
        return None


def test_qualified_referral_adds_only_one_uzs_credit_once():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        previous_factory = handlers.AsyncSessionLocal
        handlers.AsyncSessionLocal = session_factory
        try:
            async with session_factory() as session:
                inviter = User(
                    telegram_id=10101,
                    username="inviter",
                    first_name="Inviter",
                    referral_code="INVITER101",
                )
                referred = User(
                    telegram_id=20202,
                    username="referred",
                    first_name="Referred",
                    referral_code="REFER20202",
                    phone_number="+998901234567",
                    phone_verified=True,
                )
                session.add_all([inviter, referred])
                await session.flush()
                session.add(Referral(
                    inviter_user_id=inviter.id,
                    referred_user_id=referred.id,
                    status="pending",
                ))
                session.add_all([
                    BotSetting(key="subscription_enabled", value="1"),
                    BotSetting(key="referral_reward_amount", value="1500"),
                ])
                await session.commit()

            bot = FakeBot()
            await handlers.qualify_referral_if_subscribed(bot, 20202)
            await handlers.qualify_referral_if_subscribed(bot, 20202)

            async with session_factory() as session:
                inviter = (
                    await session.execute(
                        select(User).where(User.telegram_id == 10101)
                    )
                ).scalar_one()
                rows = (
                    await session.execute(
                        select(WalletLedger).where(WalletLedger.user_id == inviter.id)
                    )
                ).scalars().all()

                assert await handlers.get_balance(session, inviter.id) == 1500
                assert len(rows) == 1
                assert rows[0].currency == "UZS"
                assert rows[0].amount_minor == 1500
        finally:
            handlers.AsyncSessionLocal = previous_factory
            await engine.dispose()

    asyncio.run(scenario())


def test_unverified_referred_user_does_not_qualify_until_phone_is_verified():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        previous_factory = handlers.AsyncSessionLocal
        handlers.AsyncSessionLocal = session_factory
        try:
            async with session_factory() as session:
                inviter = User(
                    telegram_id=11101,
                    username="inviter",
                    first_name="Inviter",
                    referral_code="INVITER111",
                )
                referred = User(
                    telegram_id=22202,
                    username="referred",
                    first_name="Referred",
                    referral_code="REFER22202",
                    phone_verified=False,
                )
                session.add_all([inviter, referred])
                await session.flush()
                session.add(Referral(
                    inviter_user_id=inviter.id,
                    referred_user_id=referred.id,
                    status="pending",
                ))
                session.add_all([
                    BotSetting(key="subscription_enabled", value="1"),
                    BotSetting(key="referral_reward_amount", value="1500"),
                ])
                await session.commit()

            bot = FakeBot()
            await handlers.qualify_referral_if_subscribed(bot, 22202)
            async with session_factory() as session:
                inviter = (
                    await session.execute(select(User).where(User.telegram_id == 11101))
                ).scalar_one()
                assert await handlers.get_balance(session, inviter.id) == 0
                referral = (
                    await session.execute(
                        select(Referral)
                        .join(User, User.id == Referral.referred_user_id)
                        .where(User.telegram_id == 22202)
                    )
                ).scalar_one()
                assert referral.status == "pending"

            async with session_factory() as session:
                referred = (
                    await session.execute(select(User).where(User.telegram_id == 22202))
                ).scalar_one()
                referred.phone_number = "+998901234567"
                referred.phone_verified = True
                await session.commit()

            await handlers.qualify_referral_if_subscribed(bot, 22202)
            async with session_factory() as session:
                inviter = (
                    await session.execute(select(User).where(User.telegram_id == 11101))
                ).scalar_one()
                assert await handlers.get_balance(session, inviter.id) == 1500
        finally:
            handlers.AsyncSessionLocal = previous_factory
            await engine.dispose()

    asyncio.run(scenario())


def test_stars_requirement_counts_only_phone_verified_qualified_referrals():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        async with session_factory() as session:
            inviter = User(
                telegram_id=90909,
                username="inviter",
                first_name="Inviter",
                referral_code="INVITER90909",
            )
            session.add(inviter)
            await session.flush()

            for index in range(20):
                invited = User(
                    telegram_id=91000 + index,
                    username=f"verified{index}",
                    first_name="Verified",
                    referral_code=f"VERIFIED{index:04d}",
                    phone_number=f"+99890000{index:04d}",
                    phone_verified=True,
                )
                session.add(invited)
                await session.flush()
                session.add(Referral(
                    inviter_user_id=inviter.id,
                    referred_user_id=invited.id,
                    status="qualified",
                ))

            unverified = User(
                telegram_id=92001,
                username="unverified",
                first_name="Unverified",
                referral_code="UNVERIFIED01",
                phone_verified=False,
            )
            pending = User(
                telegram_id=92002,
                username="pending",
                first_name="Pending",
                referral_code="PENDING0002",
                phone_verified=True,
                phone_number="+998901112222",
            )
            session.add_all([unverified, pending])
            await session.flush()
            session.add_all([
                Referral(inviter_user_id=inviter.id, referred_user_id=unverified.id, status="qualified"),
                Referral(inviter_user_id=inviter.id, referred_user_id=pending.id, status="pending"),
            ])
            await session.commit()

            assert await handlers.get_verified_referral_count(session, inviter.id) == 20

        await engine.dispose()

    asyncio.run(scenario())


def test_admin_settings_keyboard_exposes_cash_stars_and_referral_controls():
    keyboard = admin_settings_keyboard()
    callbacks = {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    }
    assert "admin:setting:cash_payout" in callbacks
    assert "admin:setting:stars_payout" in callbacks
    assert "admin:setting:stars_min_referrals" in callbacks


def test_cash_and_stars_buttons_use_the_same_uzs_package():
    keyboard = payout_options_keyboard(20_000, 100)
    buttons = [
        (button.text, button.callback_data)
        for row in keyboard.inline_keyboard
        for button in row
    ]
    assert buttons == [
        ("💵 20,000 so‘m — pul yechish", "payout:money"),
        ("⭐ 100 Stars — yechish", "payout:stars"),
    ]


def test_cash_and_stars_redemptions_both_debit_only_the_same_uzs_wallet():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            user = User(
                telegram_id=30303,
                username="walletuser",
                first_name="Wallet",
                referral_code="WALLET30303",
            )
            session.add(user)
            await session.flush()
            session.add(WalletLedger(
                user_id=user.id,
                amount_minor=40_000,
                currency="UZS",
                event_type="referral_reward",
                reference="test-wallet:uzs-credit",
            ))
            await session.commit()

            # Cash withdrawal: reserve the minimum 20,000 UZS package.
            cash_request = WithdrawalRequest(
                user_id=user.id,
                payout_method="money",
                amount_uzs=20_000,
                stars_amount=0,
                status="pending",
            )
            session.add(cash_request)
            await session.flush()
            session.add(WalletLedger(
                user_id=user.id,
                amount_minor=-20_000,
                currency="UZS",
                event_type="withdrawal_reserved",
                reference=f"withdrawal:{cash_request.id}",
            ))
            await session.commit()
            assert await handlers.get_balance(session, user.id) == 20_000

            # After the first request is paid, Stars withdrawal reserves the same UZS amount.
            cash_request.status = "paid"
            stars_request = WithdrawalRequest(
                user_id=user.id,
                payout_method="stars",
                amount_uzs=20_000,
                stars_amount=100,
                status="pending",
            )
            session.add(stars_request)
            await session.flush()
            session.add(WalletLedger(
                user_id=user.id,
                amount_minor=-20_000,
                currency="UZS",
                event_type="withdrawal_reserved",
                reference=f"withdrawal:{stars_request.id}",
            ))
            await session.commit()

            assert await handlers.get_balance(session, user.id) == 0
            assert stars_request.amount_uzs == 20_000
            assert stars_request.stars_amount == 100
            assert {row.currency for row in (
                await session.execute(
                    select(WalletLedger).where(WalletLedger.user_id == user.id)
                )
            ).scalars().all()} == {"UZS"}

        await engine.dispose()

    asyncio.run(scenario())


def test_payout_proof_is_stored_against_the_withdrawal_request():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        async with session_factory() as session:
            user = User(
                telegram_id=40404,
                username="proofuser",
                first_name="Proof",
                referral_code="PROOF40404",
            )
            session.add(user)
            await session.flush()
            request = WithdrawalRequest(
                user_id=user.id,
                payout_method="stars",
                amount_uzs=20_000,
                stars_amount=100,
                status="awaiting_proof",
            )
            session.add(request)
            await session.flush()
            proof = PayoutProof(
                withdrawal_request_id=request.id,
                admin_telegram_id=50505,
                telegram_file_id="telegram-file-id",
                media_type="photo",
                caption="Stars gift transfer confirmation",
            )
            session.add(proof)
            request.status = "paid"
            await session.commit()

            stored = (
                await session.execute(
                    select(PayoutProof).where(
                        PayoutProof.withdrawal_request_id == request.id
                    )
                )
            ).scalar_one()
            assert stored.telegram_file_id == "telegram-file-id"
            assert request.status == "paid"

        await engine.dispose()

    asyncio.run(scenario())
