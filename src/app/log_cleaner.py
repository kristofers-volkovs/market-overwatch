"""Deletes the saved log records that are older than the owner wants to keep them."""

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.clock import utc_now
from src.app.error_service import ErrorService
from src.app.repeated_action import repeated_action
from src.app.settings_service import SettingsService
from src.db.repositories.protocols import LogRepositoryProtocol

logger = logging.getLogger(__name__)

SECONDS_BETWEEN_CLEANINGS = 24 * 60 * 60.0


class LogCleaner:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings_service: SettingsService,
        log_repository: LogRepositoryProtocol,
        error_service: ErrorService,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__settings_service = settings_service
        self.__log_repository = log_repository
        self.__error_service = error_service
        self.__now = now

    def running(self) -> AbstractAsyncContextManager[None]:
        """Clean at once and then daily, in the background, until the block ends."""
        return repeated_action(
            action=self.delete_old_records,
            description="deleting old log records",
            seconds_between=SECONDS_BETWEEN_CLEANINGS,
            error_service=self.__error_service,
        )

    async def delete_old_records(self) -> None:
        retention = self.__settings_service.log_retention()
        async with self.__session_factory() as session:
            deleted_count = await self.__log_repository.delete_older_than(
                session=session, created_before=self.__now() - retention
            )
            await session.commit()
        logger.info(
            "Log records older than %d days deleted: %d", retention.days, deleted_count
        )
