"""Keeps the row of every scan up to date, saves its errors and logs its start and end."""

import logging
import time
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.active_scan import ActiveScan, ScanRequest
from src.app.clock import utc_now
from src.app.dto import ScanStats
from src.app.error_service import ErrorService
from src.app.scan_label import scan_label
from src.app.target_text import filters_log_text, search_log_text
from src.configs import describe_exception
from src.db import Scan, ScanStatus
from src.db.repositories.protocols import ScanRepositoryProtocol

logger = logging.getLogger(__name__)


def error_line(error: Exception) -> str:
    """The error in one line: its description with whitespace collapsed."""
    return " ".join(describe_exception(error).split())


class ScanRecorder:
    """Only `add` and `write_counts` raise when the database fails.

    For the others the error is saved or logged: a `/scrape` needs no database to go on.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        scan_repository: ScanRepositoryProtocol,
        error_service: ErrorService,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__session_factory = session_factory
        self.__scan_repository = scan_repository
        self.__error_service = error_service
        self.__now = now
        self.__monotonic = monotonic

    async def add(self, request: ScanRequest) -> ActiveScan:
        """Store the scan as queued."""
        async with self.__session_factory() as session:
            stored = await self.__scan_repository.add(
                session=session,
                instance=Scan(
                    target_id=request.target_id,
                    label=scan_label(target=request.target).model_dump(mode="json"),
                    kind=request.kind,
                    status=ScanStatus.QUEUED,
                    stats=ScanStats(activity="queued").model_dump(mode="json"),
                    started_at=None,
                    finished_at=None,
                ),
            )
            await session.commit()
        return ActiveScan(
            scan_id=stored.id, request=request, monotonic=self.__monotonic
        )

    async def start(self, scan: ActiveScan) -> None:
        request = scan.request
        scan.start()
        scan.activity = "opening the list"
        logger.info(
            "Scan started: scan_id=%d target_id=%s kind=%s page_limit=%d target=%s"
            " search=%s filters=%s",
            scan.scan_id,
            request.target_id,
            request.kind,
            request.page_limit,
            request.target.display_url,
            search_log_text(target=request.target),
            filters_log_text(target=request.target),
        )
        try:
            async with self.__session_factory() as session:
                await self.__scan_repository.mark_running(
                    session=session, scan_id=scan.scan_id, started_at=self.__now()
                )
                await session.commit()
        except Exception as error:
            await self.save_error(scan=scan, error=error)

    async def write_progress(self, scan: ActiveScan) -> None:
        """Write how far the scan is, in a session of its own."""
        try:
            async with self.__session_factory() as session:
                await self.write_counts(session=session, scan=scan, counts=scan.counts)
                await session.commit()
        except Exception as error:
            await self.save_error(scan=scan, error=error)

    async def write_counts(
        self, *, session: AsyncSession, scan: ActiveScan, counts: ScanStats
    ) -> None:
        """Add the scan's progress with these counts to the caller's commit."""
        await self.__scan_repository.write_stats(
            session=session,
            scan_id=scan.scan_id,
            stats=scan.stats_with(counts).model_dump(mode="json"),
        )

    async def save_error(self, *, scan: ActiveScan, error: Exception) -> None:
        scan.error_lines.append(error_line(error))
        error_id = await self.__error_service.save(error=error, scan_id=scan.scan_id)
        if error_id is not None:
            scan.error_ids.append(error_id)

    async def end(self, *, scan: ActiveScan, status: ScanStatus | None) -> None:
        """Write the final status; a scan that did nothing, None, leaves no row."""
        try:
            async with self.__session_factory() as session:
                if status is None:
                    await self.__scan_repository.delete_unended(
                        session=session, scan_id=scan.scan_id
                    )
                else:
                    scan.activity = ""
                    await self.__scan_repository.complete(
                        session=session,
                        scan_id=scan.scan_id,
                        status=status,
                        stats=scan.stats().model_dump(mode="json"),
                        finished_at=self.__now(),
                    )
                await session.commit()
        except Exception as error:
            await self.save_error(scan=scan, error=error)
        self.__log_end(scan=scan, status=status)

    async def interrupt_unended(self) -> None:
        """Mark the scans the last run of the application left unended."""
        async with self.__session_factory() as session:
            scan_count = await self.__scan_repository.interrupt_unended(
                session=session, finished_at=self.__now()
            )
            await session.commit()
        if scan_count:
            logger.info("Scans interrupted by the last stop: %d", scan_count)

    def __log_end(self, *, scan: ActiveScan, status: ScanStatus | None) -> None:
        if status is None:
            logger.info("Scan skipped: scan_id=%d", scan.scan_id)
            return
        stats = scan.stats()
        logger.info(
            "Scan finished: scan_id=%d status=%s pages_read=%d rows_seen=%d"
            " new_products=%d seen_products=%d snapshots_written=%d"
            " details_fetched=%d skipped_rows=%s elapsed_seconds=%.1f errors=%s",
            scan.scan_id,
            status,
            stats.pages_read,
            stats.rows_seen,
            stats.new_products,
            stats.seen_products,
            stats.snapshots_written,
            stats.details_fetched,
            stats.skipped_rows,
            stats.elapsed_seconds,
            ", ".join(map(str, scan.error_ids)) or "none",
        )
