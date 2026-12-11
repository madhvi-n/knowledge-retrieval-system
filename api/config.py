"""Settings read from environment variables only."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str = "postgresql+psycopg://retriv:retriv@localhost:5432/retriv"
    redis_url: str = "redis://localhost:6379/0"
    dev_login: bool = False

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def check_production(self) -> None:
        """Refuse to start in production with unsafe or missing settings."""
        if not self.is_production:
            return
        if self.dev_login:
            raise RuntimeError("DEV_LOGIN must be off in production")
        for name in ("database_url", "redis_url"):
            if name.upper() not in __import__("os").environ:
                raise RuntimeError(f"{name.upper()} is required in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
