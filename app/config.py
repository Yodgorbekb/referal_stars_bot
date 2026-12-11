from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_name: str = 'MyBot'
    app_env: str = 'development'
    debug: bool = True
    secret_key: str = Field(default='unsafe-development-secret-change-me')
    log_level: str = 'INFO'
    public_base_url: str = 'http://localhost:8000'

    bot_token: str = ''
    bot_username: str = ''
    webapp_url: str = ''
    channel_id: str = ''
    channel_public_url: str = ''
    channel_invite_ttl_seconds: int = 86400
    admin_ids: str = ''

    database_url: str = 'sqlite+aiosqlite:///./mybot.db'
    redis_url: str = 'redis://localhost:6379/0'
    cors_origins: str = 'http://localhost:5173'

    telegram_init_data_max_age_seconds: int = 86400
    referral_reward_amount: int = 1000
    withdrawal_threshold_uzs: int = 20000

    @property
    def cors_origin_list(self) -> list[str]:
        return [value.strip() for value in self.cors_origins.split(',') if value.strip()]

    @property
    def admin_id_list(self) -> set[int]:
        # Accept one ID, comma-separated IDs, and optional bracket notation.
        cleaned = self.admin_ids.strip().strip('[]').replace(' ', ',')
        values = (part.strip().strip("\\\"'") for part in cleaned.split(','))
        return {int(value) for value in values if value.isdigit()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
