from fastapi import APIRouter, Depends

from app.api.auth import telegram_user

router = APIRouter(prefix='/api', tags=['mini-app'])

@router.get('/me')
async def get_me(user: dict = Depends(telegram_user)):  # noqa: B008
    return {'telegram_id': user['id'], 'first_name': user.get('first_name'), 'username': user.get('username')}
