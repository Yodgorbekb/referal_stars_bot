# Referral Starts Bot

Telegram referral bot built with Aiogram 3, SQLAlchemy async and SQLite by default.

## User flow

- `/start` creates a profile and a personal referral deep link.
- New users can be associated with one inviter. Self-referrals and repeat referral rewards are prevented.
- Onboarding requires two checks: joining every active required channel, then sharing the user's own Telegram contact using the bot's contact-request button.
- Typed phone numbers and contacts belonging to another Telegram user are rejected. The phone number is stored for account verification and abuse prevention; explain this purpose to users before they share it.
- A referral qualifies only after the invited user has passed both the channel-membership and phone-contact checks. A contact alone does not prove that a person is genuine or prevent someone from operating multiple Telegram accounts.
- Each qualified referral credits the user's one UZS wallet.
- The same UZS balance can be redeemed using either cash or a Telegram Stars payout option. These are alternative ways to redeem the same minimum UZS package; there is no separate Stars wallet.
- The Balance screen shows the UZS amount and a calculated Stars equivalent using the admin's configured package ratio.
- The user can have only one payout request awaiting processing at a time.
- The reply keyboard includes Cabinet, Invite, Balance, History and Contact.

## Single-wallet conversion

The admin configures:
- Referral reward in UZS.
- Minimum payout package in UZS.
- Telegram Stars amount paid for one minimum UZS package.
- Whether cash payout is enabled.
- Whether the Stars payout option is enabled.
- The minimum number of fully qualified referrals required before a Stars payout is available (default: 20).

Example:
- Minimum payout package: 20,000 UZS.
- Stars amount per package: 100 Stars.
- User's UZS balance: 40,000 UZS.
- Displayed conversion: 200 Stars equivalent.
- Selecting either cash or Stars reserves exactly 20,000 UZS for that request. The other 20,000 UZS remains in the same wallet for a later request.

The Stars equivalent is an admin-defined redemption ratio, not an official UZS/Telegram exchange rate.

Admin settings are available through `/admin → Bonus va yechish sozlamalari`:
- `Referral bonusi (so‘m)`
- `Minimal pul yechish`
- `Stars miqdori (har bir limit uchun)`
- `Pul yechishni yoqish/o‘chirish`
- `Stars yechishni yoqish/o‘chirish`
- `Stars uchun referral talabi`

## Cash and Stars fulfilment

Cash and Stars payout methods have separate admin switches. When cash payout is disabled, cash buttons are hidden and direct cash payout callbacks are rejected. Stars can remain enabled independently. By default, a Stars request requires 20 phone-verified, channel-qualified referrals and the configured minimum UZS wallet balance; the default reward of 1,000 UZS per qualified referral means 20 such referrals yield the default 20,000 UZS package for 100 Stars.

### Cash

1. The user selects cash redemption.
2. The bot reserves the configured minimum UZS package.
3. The admin and user agree on a safe external payout method through the in-bot Contact flow.
4. The admin makes the external payment.
5. The admin presses `To‘lov bajarildi — chek yuborish` and uploads a receipt screenshot.
6. The bot sends that screenshot to the user and only then marks the request as paid.

Never ask a user to send a card PIN, CVV, expiry date or one-time password through the bot.

### Telegram Stars

1. The user must have at least the configured number of fully qualified referrals (default 20). A referral counts only after the invited user has joined every active required channel and shared their own Telegram contact.
2. The user selects Stars redemption. The bot also requires the minimum UZS wallet balance (default 20,000 UZS), reserves that package from the same UZS wallet and records the configured Stars amount (default 100).
3. The admin fulfils the Stars payment through Telegram's supported user-side Stars gifting flow.
4. The admin presses `To‘lov bajarildi — chek yuborish` and uploads a screenshot showing the Stars gift was sent.
5. The bot sends that screenshot to the user and only then marks the request as paid.

**Telegram limitation:** Bot API `sendGift` is not used for this Stars payout. Telegram states that gifts sent using Bot API `sendGift` cannot be converted into Stars by the recipient. A user-to-user Stars gift is a separate Telegram payment flow; the admin's external fulfilment is manual in this MVP. The configured UZS-to-Stars ratio is a business rule, not a Telegram exchange rate.

### Rejection and proof handling

- Rejecting a pending or proof-waiting request refunds the exact reserved UZS amount.
- Payouts remain in `awaiting_proof` until the admin uploads an image.
- The proof photo's Telegram file ID, admin ID and related payout request are stored in the `payout_proofs` table.
- If the admin pauses proof upload with `/cancel`, the request remains open and the UZS amount stays reserved. Admin can resume from `/admin → Payout so‘rovlari`.
- Proof photos are sent to the user before the payout is marked `paid`.

## In-bot contact

- A user starts contact from the `📩 Aloqa` button; the user initiates the conversation.
- The bot forwards messages to admins; admins reply through the bot.
- Basic in-process rate limits are enabled: 15 seconds between messages and 8 messages per hour per user.
- These limits reset when the bot restarts and are not shared across multiple bot instances. Use persistent/shared rate limiting before multi-instance production.

## Admin flow

- `/admin` is available only to Telegram IDs registered as bot admins.
- Admins manage required channels, administrators, reward amounts, payout limits, Stars conversion and pending payout requests.
- The owner role cannot be removed through the admin list.
- The public Telegram command menu does not list `/admin`.

## Configure

Copy `.env.example` to `.env` and configure:

- `BOT_TOKEN`: token from BotFather. Keep it secret.
- `BOT_USERNAME`: bot username; `@` is optional.
- `CHANNEL_ID`: public channel username or private numeric `-100...` ID.
- `ADMIN_IDS`: comma-separated numeric Telegram user IDs.
- `DATABASE_URL`: SQLite by default; PostgreSQL is recommended for production.
- `APP_ENV`, `DEBUG` and `SECRET_KEY`: secure production values are required before deployment.

The bot must be an administrator in each required channel with permission to create invite links and approve join requests.

Never share or commit `.env`, bot tokens or database files containing user information.

## Run locally

```bash
source .venv/bin/activate
python -m app.bot
```

Run the optional API separately:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Tests

```bash
pytest
```

## Production readiness

Before serving real users or selling/deploying this project, complete and verify:

1. PostgreSQL configuration and versioned Alembic migrations. Production schema changes should not rely on `create_all`.
2. Persistent rate limiting and durable support conversation controls.
3. Abuse/fraud checks, payout limits and admin audit logs.
4. A trusted, compliant cash payout process. Cash payouts are manual in this MVP.
5. A documented Stars fulfilment process and a funded reserve. The bot does not automatically send user-to-user Stars.
6. Backup/restore tests, monitoring, process supervision, secure secrets management and HTTPS for the optional API.
7. End-to-end Telegram testing for subscription qualification, duplicate referrals, single-wallet cash/Stars redemptions, rejection/refunds, proof forwarding and interrupted proof uploads.

Do not advertise a direct Telegram Stars balance transfer through Bot API `sendGift`.
