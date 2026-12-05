"""Fixtures shared by `tests/` and `scenarios/`: test settings, the migration head."""

from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

import src.db
from src.configs import Settings

pytest_plugins = ["scenarios.harness.fixtures"]

REPOSITORY_ROOT = Path(__file__).resolve().parent
ENV_FILE = REPOSITORY_ROOT / ".env"
MIGRATIONS_DIRECTORY = Path(src.db.__file__).resolve().parent / "migrations"

TEST_DATABASE_NAME = "market_overwatch_test"


class PostgresConnectionSettings(BaseSettings):
    """The only values tests take from the environment / `.env`: where PostgreSQL is."""

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 54329
    POSTGRES_USER: str
    POSTGRES_PASSWORD: SecretStr


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Explicit test Settings; only the connection values come from the environment."""
    try:
        postgres = PostgresConnectionSettings()
    except ValidationError as exc:
        pytest.fail(
            f"PostgreSQL credentials missing ({exc.error_count()} errors). "
            "Copy .env.template to .env (or export POSTGRES_USER and "
            "POSTGRES_PASSWORD) before running the tests.",
            pytrace=False,
        )
    return Settings(
        _env_file=None,
        LOGGING_LEVEL="DEBUG",
        POSTGRES_HOST=postgres.POSTGRES_HOST,
        POSTGRES_PORT=postgres.POSTGRES_PORT,
        POSTGRES_DB=TEST_DATABASE_NAME,
        POSTGRES_USER=postgres.POSTGRES_USER,
        POSTGRES_PASSWORD=postgres.POSTGRES_PASSWORD,
        DISCORD_BOT_TOKEN=SecretStr("test-token-never-sent"),
        DISCORD_GUILD_ID=None,
        DISCORD_OWNER_ID=1,
        SSLV_REQUEST_DELAY_SECONDS=0.0,
        SSLV_USER_AGENT="market-overwatch-tests",
    )


@pytest.fixture(scope="session")
def head_revision() -> str:
    """Head revision according to the migration scripts on disk."""
    head = ScriptDirectory(str(MIGRATIONS_DIRECTORY)).get_current_head()
    assert head is not None, f"no Alembic revisions found in {MIGRATIONS_DIRECTORY}"
    return head
