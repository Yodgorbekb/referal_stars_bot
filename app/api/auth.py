import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import HTTPException, Request

from app.config import get_settings


def validate_telegram_init_data(init_data: str) -> dict:
    settings = get_settings()
    if not settings.bot_token:
        raise HTTPException(status_code=503, detail='Bot token is not configured')
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop('hash', None)
    if not received_hash:
        raise HTTPException(status_code=401, detail='Missing Telegram initData hash')
    try:
        auth_date = int(parsed.get('auth_date', '0'))
    except ValueError as exc:
        raise HTTPException(status_code=401, detail='Invalid auth_date') from exc
    if auth_date <= 0 or time.time() - auth_date > settings.telegram_init_data_max_age_seconds:
        raise HTTPException(status_code=401, detail='Telegram initData expired')
    check = '\n'.join(f'{key}={value}' for key, value in sorted(parsed.items()))
    secret = hmac.new(b'WebAppData', settings.bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise HTTPException(status_code=401, detail='Invalid Telegram initData signature')
    try:
        return json.loads(parsed['user'])
    except (KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=401, detail='Invalid Telegram user payload') from exc


async def telegram_user(request: Request) -> dict:
    data = request.headers.get('X-Telegram-Init-Data', '')
    if not data:
        raise HTTPException(status_code=401, detail='Telegram initData header required')
    return validate_telegram_init_data(data)
