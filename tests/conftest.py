"""Shared fixtures: test settings, the throwaway test database, per-test rollback."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

import src.db
from src.configs import Settings
from src.db import run_migrations

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPOSITORY_ROOT / ".env"
MIGRATIONS_DIRECTORY = Path(src.db.__file__).resolve().parent / "migrations"

TEST_DATABASE_NAME = "market_overwatch_test"
MAINTENANCE_DATABASE_NAME = "postgres"
DROP_TEST_DATABASE = f'DROP DATABASE IF EXISTS "{TEST_DATABASE_NAME}" WITH (FORCE)'
CREATE_TEST_DATABASE = f'CREATE DATABASE "{TEST_DATABASE_NAME}"'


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
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Create, migrate and finally drop `market_overwatch_test`; yield an engine bound to it."""
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME),
        # CREATE/DROP DATABASE cannot run inside a transaction.
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            await maintenance.execute(text(DROP_TEST_DATABASE))
            await maintenance.execute(text(CREATE_TEST_DATABASE))
    except Exception as exc:
        await maintenance_engine.dispose()
        pytest.fail(
            f"Cannot prepare test database {TEST_DATABASE_NAME!r} on "
            f"{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}: "
            f"{type(exc).__name__}: {exc}\n"
            "Is PostgreSQL running? Start it with `make run-db` "
            "(`make test` does this for you). Check POSTGRES_* in .env.",
            pytrace=False,
        )

    # NullPool: no pooled connection outlives its test or blocks the final DROP.
    test_engine = create_async_engine(settings.database_url(), poolclass=NullPool)
    try:
        await run_migrations(engine=test_engine)
        yield test_engine
    finally:
        await test_engine.dispose()
        async with maintenance_engine.connect() as maintenance:
            await maintenance.execute(text(DROP_TEST_DATABASE))
        await maintenance_engine.dispose()


@pytest.fixture(scope="session")
def head_revision() -> str:
    """Head revision according to the migration scripts on disk."""
    head = ScriptDirectory(str(MIGRATIONS_DIRECTORY)).get_current_head()
    assert head is not None, f"no Alembic revisions found in {MIGRATIONS_DIRECTORY}"
    return head


@pytest.fixture
async def connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One connection per test inside an outer transaction that is always rolled back."""
    async with engine.connect() as test_connection:
        outer_transaction = await test_connection.begin()
        try:
            yield test_connection
        finally:
            if outer_transaction.is_active:
                await outer_transaction.rollback()


@pytest.fixture
def session_factory(connection: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """Session factory for services; `commit()` only releases a savepoint."""
    return async_sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A session for direct use in a test (seeding rows, asserting on the database)."""
    async with session_factory() as test_session:
        yield test_session
