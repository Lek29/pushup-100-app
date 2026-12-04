from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://pushup:pushup@127.0.0.1:5433/pushup"
    bot_token: str = ""
    mini_app_url: str = "http://localhost:8000"
    app_access_password: str = ""
    debug: bool = False
    debug_dev_telegram_id: int | None = None

    @field_validator("app_access_password")
    @classmethod
    def _access_password(cls, value: str) -> str:
        if len(value.strip()) < 4:
            raise ValueError("APP_ACCESS_PASSWORD must be at least 4 non-space characters")
        return value


settings = Settings()
