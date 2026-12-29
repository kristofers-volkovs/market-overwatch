"""Queues the shallow and deep scans of the watched targets when they are due."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.clock import utc_now
from src.app.error_service import ErrorService
from src.app.exceptions import ScanAlreadyQueuedError
from src.app.scan_pool import ScanPool
from src.app.scan_schedule import ScanIntervals, due_scan_kind
from src.app.settings_service import SettingsService
from src.app.stored_rows import scan_target_from_stored
from src.app.target_scan_service import TargetScanService, target_scan_request
from src.configs import error_context
from src.db import OverwatchTarget, ScanKind
from src.db.repositories.protocols import (
    OverwatchTargetRepositoryProtocol,
    ScanRepositoryProtocol,
)

logger = logging.getLogger(__name__)

SECONDS_BETWEEN_SCHEDULER_WAKES = 30.0


class ScanScheduler:
    """Due times come from the scans' rows, so a restart changes none; interrupted scans
    do not count.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings_service: SettingsService,
        scan_pool: ScanPool,
        target_scan_service: TargetScanService,
        target_repository: OverwatchTargetRepositoryProtocol,
        scan_repository: ScanRepositoryProtocol,
        error_service: ErrorService,
        seconds_between_wakes: float,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__settings_service = settings_service
        self.__scan_pool = scan_pool
        self.__target_scan_service = target_scan_service
        self.__target_repository = target_repository
        self.__scan_repository = scan_repository
        self.__error_service = error_service
        self.__seconds_between_wakes = seconds_between_wakes
        self.__now = now
        # A scan that was not queued has no row, so its target stays due.
        self.__failed_to_queue_at: dict[int, datetime] = {}

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Queue due scans in the background until the block ends."""
        task = asyncio.create_task(self.__wake_forever(), name="scan-scheduler")
        try:
            yield
        finally:
            task.cancel()
            await asyncio.wait({task})

    async def __wake_forever(self) -> None:
        while True:
            try:
                with error_context("queueing the due scans"):
                    await self.queue_due_scans()
            except Exception as error:
                await self.__error_service.save(error=error)
            await asyncio.sleep(self.__seconds_between_wakes)

    async def queue_due_scans(self) -> None:
        """One wake: at most one scan for every target that has none waiting or running."""
        intervals = self.__settings_service.scan_intervals()
        async with self.__session_factory() as session:
            targets = await self.__target_repository.list_active(session=session)
            # Asked before the start times: a scan that ends in between has its start there.
            idle_targets = [
                target
                for target in targets
                if not self.__scan_pool.has_target(target_id=target.id)
            ]
            latest_starts = await self.__scan_repository.latest_starts_by_target(
                session=session, target_ids=[target.id for target in idle_targets]
            )
        now = self.__now()
        for target in idle_targets:
            kind = due_scan_kind(
                now=now,
                latest_starts=latest_starts.get(target.id),
                intervals=intervals,
            )
            if kind is None or self.__failed_lately(
                target_id=target.id, now=now, intervals=intervals
            ):
                continue
            await self.__queue_scan(target=target, kind=kind)

    def __failed_lately(
        self, *, target_id: int, now: datetime, intervals: ScanIntervals
    ) -> bool:
        failed_at = self.__failed_to_queue_at.get(target_id)
        return failed_at is not None and now - failed_at < intervals.shallow

    async def __queue_scan(self, *, target: OverwatchTarget, kind: ScanKind) -> None:
        """A failure is saved, so that the other targets still get their scans."""
        try:
            with error_context(
                "queueing a scheduled scan", target_id=target.id, kind=kind
            ):
                await self.__scan_pool.submit(
                    target_scan_request(
                        target=scan_target_from_stored(target=target),
                        target_id=target.id,
                        kind=kind,
                        target_scan_service=self.__target_scan_service,
                    )
                )
        except ScanAlreadyQueuedError:
            # The owner asked for one since this wake began.
            return
        except Exception as error:
            self.__failed_to_queue_at[target.id] = self.__now()
            await self.__error_service.save(error=error)
            return
        self.__failed_to_queue_at.pop(target.id, None)
        logger.info("Scheduled scan queued: target_id=%d kind=%s", target.id, kind)
