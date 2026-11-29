"""Runtime configuration loaded from environment variables and `.env`."""

from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

DEFAULT_SSLV_USER_AGENT = (
    "Market-Overwatch/0.1 (personal non-commercial classifieds watcher; "
    "one request every few seconds)"
)


class Settings(BaseSettings):
    """Every runtime setting; environment variables override values from `.env`."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    LOGGING_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 54329
    POSTGRES_DB: str = "market_overwatch"
    POSTGRES_USER: str
    POSTGRES_PASSWORD: SecretStr

    DISCORD_BOT_TOKEN: SecretStr
    DISCORD_GUILD_ID: int | None = None
    DISCORD_OWNER_ID: int

    SSLV_REQUEST_DELAY_SECONDS: float = 2.0
    SSLV_USER_AGENT: str = DEFAULT_SSLV_USER_AGENT

    def database_url(self, *, database: str | None = None) -> URL:
        """Build the asyncpg URL, optionally for a database other than POSTGRES_DB."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD.get_secret_value(),
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB if database is None else database,
        )
