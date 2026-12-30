"""What the scans are doing and how the ended ones went, a page at a time."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.active_scan import ActiveScan
from src.app.dto import ScanPage, ScanStats, ScanSummary
from src.app.paging import page_position
from src.app.scan_label import ScanLabel, describe_label, scan_label
from src.app.scan_pool import ScanPool
from src.app.scraper_registry import ScraperRegistry
from src.db import Scan, ScanKind, ScanStatus
from src.db.repositories.protocols import ScanRepositoryProtocol

SCANS_PER_PAGE = 5


class ScanReportService:
    """`page_number` is clamped into 1..page_count."""

    def __init__(
        self,
        *,
        scan_pool: ScanPool,
        session_factory: async_sessionmaker[AsyncSession],
        scan_repository: ScanRepositoryProtocol,
        scraper_registry: ScraperRegistry,
    ) -> None:
        self.__scan_pool = scan_pool
        self.__session_factory = session_factory
        self.__scan_repository = scan_repository
        self.__scraper_registry = scraper_registry

    async def list_unended(self, *, page_number: int) -> ScanPage:
        """Running and waiting scans from memory, in the order they were asked for."""
        scans = self.__scan_pool.scans
        position = page_position(
            item_count=len(scans), page_size=SCANS_PER_PAGE, page_number=page_number
        )
        return ScanPage(
            scans=tuple(
                self.__summary_of_active(scan)
                for scan in scans[position.offset : position.offset + SCANS_PER_PAGE]
            ),
            page_number=position.page_number,
            page_count=position.page_count,
        )

    async def list_ended(self, *, page_number: int, include_shallow: bool) -> ScanPage:
        """Ended scans from the database, the one that ended last first."""
        async with self.__session_factory() as session:
            position = page_position(
                item_count=await self.__scan_repository.count_ended(
                    session=session, include_shallow=include_shallow
                ),
                page_size=SCANS_PER_PAGE,
                page_number=page_number,
            )
            stored_scans = await self.__scan_repository.list_ended(
                session=session,
                include_shallow=include_shallow,
                offset=position.offset,
                limit=SCANS_PER_PAGE,
            )
        return ScanPage(
            scans=tuple(self.__summary_of_stored(scan) for scan in stored_scans),
            page_number=position.page_number,
            page_count=position.page_count,
        )

    def __summary_of_active(self, scan: ActiveScan) -> ScanSummary:
        return ScanSummary(
            scan_id=scan.scan_id,
            target=describe_label(
                label=scan_label(target=scan.request.target),
                scraper_registry=self.__scraper_registry,
            ),
            kind=scan.request.kind,
            status=ScanStatus.RUNNING if scan.started_at else ScanStatus.QUEUED,
            stats=scan.stats(),
            finished_at=None,
        )

    def __summary_of_stored(self, scan: Scan) -> ScanSummary:
        return ScanSummary(
            scan_id=scan.id,
            target=describe_label(
                label=ScanLabel.model_validate(scan.label),
                scraper_registry=self.__scraper_registry,
            ),
            kind=ScanKind(scan.kind),
            status=ScanStatus(scan.status),
            stats=ScanStats.model_validate(scan.stats),
            finished_at=scan.finished_at,
        )
