"""Async engine, session factory and database readiness check."""

import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.configs import Settings
from src.db.exceptions import StorageError

logger = logging.getLogger(__name__)


def build_engine(*, settings: Settings) -> AsyncEngine:
    """Create the application's async engine; pre-ping replaces stale connections.

    Values stay out of its errors, whose text is saved: they may be a seller's words.
    """
    return create_async_engine(
        settings.database_url(), pool_pre_ping=True, hide_parameters=True
    )


def build_session_factory(*, engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create the session factory services receive."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def wait_for_database(
    *, engine: AsyncEngine, attempts: int = 30, delay_seconds: float = 1.0
) -> None:
    """Block until ``SELECT 1`` succeeds, or raise ``StorageError``."""
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except (OSError, SQLAlchemyError) as exc:
            last_error = exc
            logger.info(
                "Database not ready (attempt %d/%d): %s", attempt, attempts, exc
            )
            if attempt < attempts:
                await asyncio.sleep(delay_seconds)
        else:
            logger.info("Database is reachable")
            return
    raise StorageError(
        f"Database unreachable after {attempts} attempts"
    ) from last_error
