"""Centralized, validated configuration loaded from environment / .env."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- Telegram ---
    bot_token: str = Field(alias="BOT_TOKEN")
    admin_ids: list[int] = Field(default_factory=list, alias="ADMIN_IDS")
    telegram_api_url: str | None = Field(default=None, alias="TELEGRAM_API_URL")

    # --- PostgreSQL ---
    postgres_user: str = Field(default="botuser", alias="POSTGRES_USER")
    postgres_password: str = Field(default="botpass", alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="downloader", alias="POSTGRES_DB")
    postgres_host: str = Field(default="postgres", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")

    # --- Redis ---
    redis_host: str = Field(default="redis", alias="REDIS_HOST")
    redis_port: int = Field(default=6379, alias="REDIS_PORT")
    redis_db: int = Field(default=0, alias="REDIS_DB")

    # --- Limits / tiers ---
    free_daily_limit: int = Field(default=3, alias="FREE_DAILY_LIMIT")
    max_file_size_mb: int = Field(default=50, alias="MAX_FILE_SIZE_MB")

    # --- Sponsor channels ---
    sponsor_channels: list[str] = Field(default_factory=list, alias="SPONSOR_CHANNELS")

    # --- Spotify ---
    spotify_client_id: str | None = Field(default=None, alias="SPOTIFY_CLIENT_ID")
    spotify_client_secret: str | None = Field(default=None, alias="SPOTIFY_CLIENT_SECRET")

    # --- Auth cookies for login-gated sites (Instagram, Twitter/X, etc.) ---
    # Path to a Netscape-format cookies.txt exported from a logged-in browser.
    cookies_file: str | None = Field(default=None, alias="COOKIES_FILE")

    # --- Payments ---
    stars_premium_price: int = Field(default=150, alias="STARS_PREMIUM_PRICE")
    cryptobot_token: str | None = Field(default=None, alias="CRYPTOBOT_TOKEN")
    cryptobot_asset: str = Field(default="USDT", alias="CRYPTOBOT_ASSET")
    crypto_premium_price: float = Field(default=2.0, alias="CRYPTO_PREMIUM_PRICE")
    zarinpal_merchant_id: str | None = Field(default=None, alias="ZARINPAL_MERCHANT_ID")
    zarinpal_callback_url: str | None = Field(default=None, alias="ZARINPAL_CALLBACK_URL")

    # --- Webhook server ---
    webhook_enabled: bool = Field(default=False, alias="WEBHOOK_ENABLED")
    webhook_host: str = Field(default="0.0.0.0", alias="WEBHOOK_HOST")
    webhook_port: int = Field(default=8080, alias="WEBHOOK_PORT")
    webhook_secret: str = Field(default="change-me", alias="WEBHOOK_SECRET")

    # --- Premium duration ---
    premium_days: int = 30

    @field_validator("admin_ids", mode="before")
    @classmethod
    def _parse_admin_ids(cls, v: object) -> list[int]:
        if isinstance(v, str):
            return [int(x.strip()) for x in v.split(",") if x.strip()]
        if isinstance(v, (list, tuple)):
            return [int(x) for x in v]
        return []

    @field_validator("sponsor_channels", mode="before")
    @classmethod
    def _parse_channels(cls, v: object) -> list[str]:
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        if isinstance(v, (list, tuple)):
            return [str(x) for x in v]
        return []

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


settings = get_settings()
