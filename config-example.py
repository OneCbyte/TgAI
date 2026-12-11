"""Configuration template.

Copy this file to ``config.py`` and keep secrets in ``.env``. Application
modules import the shared ``settings`` object from ``config.py``.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str
    proxy_url: str | None = None
    telegram_api_id: int | None = None
    telegram_api_hash: str = ""
    telegram_session_path: str = "session_data/parser_session"
    telegram_proxy: str = ""
    mysql_dsn: str = "mysql+aiomysql://tgai:tgai@localhost:3306/tgai"
    mysql_ssl: bool = False
    mysql_ssl_ca: str = ""
    mysql_ssl_verify_cert: bool = True
    mysql_ssl_verify_identity: bool = True
    redis_url: str = "redis://localhost:6379/0"
    app_env: str = "local"
    expected_bot_username: str = ""
    expected_mysql_database: str = ""
    expected_redis_db: int | None = None
    # Role-specific DeepSeek settings. Each role falls back to the legacy
    # single-key settings below when its own values are empty.
    deepseek_grouper_api_key: str = ""
    deepseek_grouper_base_url: str = ""
    deepseek_grouper_model: str = ""
    deepseek_generator_api_key: str = ""
    deepseek_generator_base_url: str = ""
    deepseek_generator_model: str = ""
    deepseek_router_api_key: str = ""
    deepseek_router_base_url: str = ""
    deepseek_router_model: str = ""
    # Legacy single-key settings kept as a fallback for existing .env files.
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    operator_chat_id: int | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )


settings = Settings()
