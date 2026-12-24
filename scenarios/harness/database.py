"""The throwaway databases of tests and scenarios, made anew and dropped by each run.

Every function acts on the database that `settings.POSTGRES_DB` names.
"""

import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from scenarios.harness.errors import ScenarioHarnessError
from src.configs import Settings

MAINTENANCE_DATABASE_NAME = "postgres"
# The whole name: it is put into the SQL as it is.
THROWAWAY_DATABASE_NAME = re.compile(r"[a-z_]+_(test|scenario)")


def require_throwaway_database(*, settings: Settings) -> None:
    """The owner's own database, `market_overwatch`, must never be dropped."""
    if not THROWAWAY_DATABASE_NAME.fullmatch(settings.POSTGRES_DB):
        raise ScenarioHarnessError(
            f"database {settings.POSTGRES_DB!r} is not dropped:"
            " only lower case names ending in _test or _scenario are"
        )


@asynccontextmanager
async def maintenance_connection(
    *, settings: Settings
) -> AsyncGenerator[AsyncConnection]:
    """A connection to the `postgres` database, for statements about other databases."""
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME),
        # CREATE/DROP DATABASE cannot run inside a transaction.
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            yield maintenance
    finally:
        await maintenance_engine.dispose()


async def recreate_database(*, settings: Settings) -> None:
    require_throwaway_database(settings=settings)
    try:
        await drop_database(settings=settings)
        async with maintenance_connection(settings=settings) as maintenance:
            await maintenance.execute(text(f'CREATE DATABASE "{settings.POSTGRES_DB}"'))
    except Exception as exc:
        pytest.fail(
            f"Cannot prepare database {settings.POSTGRES_DB!r} on "
            f"{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}: "
            f"{type(exc).__name__}: {exc}\n"
            "Is PostgreSQL running? Start it with `make run-db` "
            "(`make test` and `make scenarios` do this for you). "
            "Check POSTGRES_* in .env.",
            pytrace=False,
        )


async def drop_database(*, settings: Settings) -> None:
    require_throwaway_database(settings=settings)
    async with maintenance_connection(settings=settings) as maintenance:
        await maintenance.execute(
            text(f'DROP DATABASE IF EXISTS "{settings.POSTGRES_DB}" WITH (FORCE)')
        )


async def database_exists(*, settings: Settings) -> bool:
    async with maintenance_connection(settings=settings) as maintenance:
        found = await maintenance.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": settings.POSTGRES_DB},
        )
    return found is not None
