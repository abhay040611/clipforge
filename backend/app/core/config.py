"""Settings from environment variables only. Secrets never live in code or reach the browser."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(REPO_ROOT / "infra" / ".env", REPO_ROOT / "backend" / ".env"),
                                      env_file_encoding="utf-8", extra="ignore")

    postgres_user: str = "clipforge"
    postgres_password: SecretStr = SecretStr("")
    postgres_db: str = "clipforge"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 55432
    database_url: SecretStr | None = None  # overrides the parts above when set

    def sqlalchemy_url(self, db: str | None = None) -> str:
        if self.database_url and db is None:
            return self.database_url.get_secret_value()
        return (f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password.get_secret_value()}"
                f"@{self.postgres_host}:{self.postgres_port}/{db or self.postgres_db}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
