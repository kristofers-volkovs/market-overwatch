"""Database fixtures: the throwaway test database, per-test rollback.

`settings` and `head_revision` come from the repository-root `conftest.py`.
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from src.configs import Settings
from src.db import run_migrations

MAINTENANCE_DATABASE_NAME = "postgres"


@pytest.fixture(scope="session")
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Create, migrate and finally drop `market_overwatch_test`; yield an engine bound to it."""
    test_database_name = settings.POSTGRES_DB
    drop_test_database = f'DROP DATABASE IF EXISTS "{test_database_name}" WITH (FORCE)'
    create_test_database = f'CREATE DATABASE "{test_database_name}"'
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME),
        # CREATE/DROP DATABASE cannot run inside a transaction.
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            await maintenance.execute(text(drop_test_database))
            await maintenance.execute(text(create_test_database))
    except Exception as exc:
        await maintenance_engine.dispose()
        pytest.fail(
            f"Cannot prepare test database {test_database_name!r} on "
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
            await maintenance.execute(text(drop_test_database))
        await maintenance_engine.dispose()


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
