"""Application health checks."""

import logging

from sqlalchemy import String, column, select, table
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.dto import StatusReport

logger = logging.getLogger(__name__)

PING_QUERY = select(1)
REVISION_QUERY = select(column("version_num", String)).select_from(
    table("alembic_version")
)


class StatusService:
    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.__session_factory = session_factory

    async def get_status(self) -> StatusReport:
        """Check the database round-trip and read the applied migration revision."""
        try:
            async with self.__session_factory() as session:
                await session.execute(PING_QUERY)
                revision = await session.scalar(REVISION_QUERY)
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Database status check failed: %s", exc)
            return StatusReport(database_ok=False, migration_revision=None)
        return StatusReport(database_ok=True, migration_revision=revision)
