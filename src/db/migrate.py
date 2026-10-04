"""Programmatic Alembic upgrade, used at application start and by test fixtures."""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from src.db.exceptions import MigrationError

logger = logging.getLogger(__name__)

MIGRATIONS_DIRECTORY = Path(__file__).resolve().parent / "migrations"


def build_alembic_config(connection: Connection) -> Config:
    """Build an in-memory Alembic config bound to an open connection."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIRECTORY))
    config.attributes["connection"] = connection
    return config


def upgrade_to_head(connection: Connection) -> None:
    """Run ``alembic upgrade head`` on a synchronous connection."""
    command.upgrade(build_alembic_config(connection), "head")


async def run_migrations(*, engine: AsyncEngine) -> None:
    """Upgrade to head in one transaction; a failure leaves the schema unchanged."""
    try:
        async with engine.begin() as connection:
            await connection.run_sync(upgrade_to_head)
    except Exception as exc:  # migration scripts may raise anything
        raise MigrationError("Could not apply database migrations", exc=exc) from exc
    logger.info("Database schema is at head")
