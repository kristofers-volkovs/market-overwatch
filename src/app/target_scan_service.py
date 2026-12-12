"""One scan of one stored target: a read per ad, a snapshot only when its list row changed."""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.dto import TargetScanStats
from src.app.listing import ListingRead, error_line, read_listing
from src.app.row_change import row_changed
from src.app.scrape_service import filters_log_text, utc_now
from src.configs import error_context, handle_error
from src.db import (
    OverwatchTarget,
    Read,
    Scan,
    ScanKind,
    ScanStatus,
    Snapshot,
    StorageError,
    StoredProduct,
)
from src.db.repositories.protocols import (
    OverwatchTargetRepositoryProtocol,
    ProductRepositoryProtocol,
    ReadRepositoryProtocol,
    ScanRepositoryProtocol,
    SnapshotRepositoryProtocol,
)
from src.products import FilterValue, ListingRow, RawField, ScrapedProduct
from src.scrapers.protocols import ScanTarget, ScraperProtocol

logger = logging.getLogger(__name__)


def scan_target_from_row(*, target: OverwatchTarget) -> ScanTarget:
    """The stored target as the scraper takes it; filters are not checked here."""
    return ScanTarget(
        source=target.source,
        category_path=target.category_path,
        display_url=target.display_url,
        search=target.search,
        filters=tuple(
            FilterValue.model_validate(filter_value) for filter_value in target.filters
        ),
        payload=dict(target.payload),
    )


def scan_status(*, listing: ListingRead) -> ScanStatus:
    """Failed when no list page was read, partial when a later one failed."""
    if listing.error is None:
        return ScanStatus.FINISHED
    if listing.pages_read == 0:
        return ScanStatus.FAILED
    return ScanStatus.PARTIAL


@dataclass
class ScanCounts:
    """Totals of a scan so far, kept for the stats of a scan that breaks."""

    pages_read: int = 0
    rows_seen: int = 0
    new_products: int = 0
    seen_products: int = 0
    snapshots_written: int = 0
    details_fetched: int = 0
    skipped_rows: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def to_stats(self, *, elapsed_seconds: float) -> TargetScanStats:
        return TargetScanStats(
            pages_read=self.pages_read,
            rows_seen=self.rows_seen,
            new_products=self.new_products,
            seen_products=self.seen_products,
            snapshots_written=self.snapshots_written,
            details_fetched=self.details_fetched,
            skipped_rows=self.skipped_rows,
            errors=tuple(self.errors),
            elapsed_seconds=elapsed_seconds,
        )


class TargetScanService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        scraper: ScraperProtocol,
        target_repository: OverwatchTargetRepositoryProtocol,
        product_repository: ProductRepositoryProtocol,
        snapshot_repository: SnapshotRepositoryProtocol,
        read_repository: ReadRepositoryProtocol,
        scan_repository: ScanRepositoryProtocol,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__session_factory = session_factory
        self.__scraper = scraper
        self.__target_repository = target_repository
        self.__product_repository = product_repository
        self.__snapshot_repository = snapshot_repository
        self.__read_repository = read_repository
        self.__scan_repository = scan_repository
        self.__now = now
        self.__monotonic = monotonic

    async def scan_target(
        self, *, target_id: int, kind: ScanKind, page_limit: int
    ) -> None:
        """One scan of one stored target, start to finish; never raises."""
        try:
            target = await self.__load_active_target(target_id=target_id)
            if target is None:
                logger.info(
                    "Target scan skipped: target %d is unknown or removed", target_id
                )
                return
            scan_id = await self.__start_scan(target_id=target_id, kind=kind)
        except Exception as exc:
            handle_error(exc)
            return
        counts = ScanCounts()
        started_at = self.__monotonic()
        try:
            await self.__run_scan(
                target=target,
                scan_id=scan_id,
                kind=kind,
                page_limit=page_limit,
                counts=counts,
                started_at=started_at,
            )
        except Exception as exc:
            handle_error(exc)
            await self.__complete_failed_scan(
                scan_id=scan_id,
                stats=counts.to_stats(elapsed_seconds=self.__monotonic() - started_at),
            )

    async def __load_active_target(self, *, target_id: int) -> OverwatchTarget | None:
        async with self.__session_factory() as session:
            target = await self.__target_repository.get_by_id(
                session=session, row_id=target_id
            )
        if target is None or target.is_deleted:
            return None
        return target

    async def __start_scan(self, *, target_id: int, kind: ScanKind) -> int:
        async with self.__session_factory() as session:
            scan = await self.__scan_repository.add(
                session=session,
                instance=Scan(
                    target_id=target_id,
                    kind=kind,
                    status=ScanStatus.RUNNING,
                    stats={},
                    started_at=self.__now(),
                    finished_at=None,
                ),
            )
            await session.commit()
            return scan.id

    async def __run_scan(
        self,
        *,
        target: OverwatchTarget,
        scan_id: int,
        kind: ScanKind,
        page_limit: int,
        counts: ScanCounts,
        started_at: float,
    ) -> None:
        scan_target = scan_target_from_row(target=target)
        logger.info(
            "Target scan started: target_id=%d scan_id=%d kind=%s page_limit=%d"
            " target=%s search=%s filters=%s",
            target.id,
            scan_id,
            kind,
            page_limit,
            scan_target.display_url,
            repr(scan_target.search) if scan_target.search else "none",
            filters_log_text(target=scan_target),
        )
        # All list pages first, so the list cannot shift while details are fetched.
        listing = await read_listing(
            scraper=self.__scraper, target=scan_target, page_limit=page_limit
        )
        counts.pages_read = listing.pages_read
        counts.rows_seen = listing.rows_seen
        counts.skipped_rows = dict(listing.skipped_rows)
        if listing.error is not None:
            counts.errors.append(listing.error)
        for row in listing.rows:
            await self.__handle_row(row=row, scan_id=scan_id, counts=counts)
        await self.__complete_scan(
            scan_id=scan_id,
            status=scan_status(listing=listing),
            stats=counts.to_stats(elapsed_seconds=self.__monotonic() - started_at),
        )

    async def __handle_row(
        self, *, row: ListingRow, scan_id: int, counts: ScanCounts
    ) -> None:
        """Look up, fetch with no session open, then write and commit this one ad."""
        async with self.__session_factory() as session:
            product = await self.__product_repository.get_by_source_id(
                session=session, source=row.source, source_id=row.source_id
            )
            latest = (
                None
                if product is None
                else await self.__snapshot_repository.get_latest(
                    session=session, product_id=product.id
                )
            )
        if product is None:
            scraped = await self.__fetch_detail(row=row, counts=counts)
            if scraped is not None:
                await self.__store_new_product(
                    row=row, scraped=scraped, scan_id=scan_id
                )
                counts.new_products += 1
                counts.snapshots_written += 1
            return
        counts.seen_products += 1
        if latest is not None and not row_changed(
            row=row,
            snapshot_price=latest.price,
            snapshot_currency=latest.currency,
            snapshot_row_fields=[
                RawField.model_validate(row_field) for row_field in latest.row_fields
            ],
        ):
            await self.__store_read(
                product_id=product.id, snapshot_id=latest.id, scan_id=scan_id
            )
            return
        scraped = await self.__fetch_detail(row=row, counts=counts)
        if scraped is not None:
            await self.__store_snapshot_and_read(
                product_id=product.id, row=row, scraped=scraped, scan_id=scan_id
            )
            counts.snapshots_written += 1
        elif latest is not None:
            await self.__store_read(
                product_id=product.id, snapshot_id=latest.id, scan_id=scan_id
            )

    async def __fetch_detail(
        self, *, row: ListingRow, counts: ScanCounts
    ) -> ScrapedProduct | None:
        """The detail page as scraped, or None with the error counted."""
        try:
            with error_context("fetching an ad", url=row.url):
                scraped = await self.__scraper.fetch_product(
                    row=row, scraped_at=self.__now()
                )
        except Exception as exc:
            handle_error(exc)
            counts.errors.append(error_line(exc))
            return None
        counts.details_fetched += 1
        return scraped

    async def __store_new_product(
        self, *, row: ListingRow, scraped: ScrapedProduct, scan_id: int
    ) -> None:
        written_at = self.__now()
        async with self.__session_factory() as session:
            product = await self.__product_repository.add(
                session=session,
                instance=StoredProduct(
                    source=scraped.source,
                    source_id=scraped.source_id,
                    url=scraped.url,
                    category_path=scraped.category_path,
                    first_seen_at=written_at,
                ),
            )
            await self.__add_snapshot_and_read(
                session=session,
                product_id=product.id,
                row=row,
                scraped=scraped,
                scan_id=scan_id,
                written_at=written_at,
            )
            await session.commit()

    async def __store_snapshot_and_read(
        self, *, product_id: int, row: ListingRow, scraped: ScrapedProduct, scan_id: int
    ) -> None:
        async with self.__session_factory() as session:
            await self.__add_snapshot_and_read(
                session=session,
                product_id=product_id,
                row=row,
                scraped=scraped,
                scan_id=scan_id,
                written_at=self.__now(),
            )
            await session.commit()

    async def __store_read(
        self, *, product_id: int, snapshot_id: int, scan_id: int
    ) -> None:
        async with self.__session_factory() as session:
            await self.__read_repository.add(
                session=session,
                instance=Read(
                    product_id=product_id,
                    snapshot_id=snapshot_id,
                    scan_id=scan_id,
                    read_at=self.__now(),
                ),
            )
            await session.commit()

    async def __add_snapshot_and_read(
        self,
        *,
        session: AsyncSession,
        product_id: int,
        row: ListingRow,
        scraped: ScrapedProduct,
        scan_id: int,
        written_at: datetime,
    ) -> None:
        """Title, price and row fields from the list row; description and raw fields from the detail page."""
        snapshot = await self.__snapshot_repository.add(
            session=session,
            instance=Snapshot(
                product_id=product_id,
                title=row.title,
                description=scraped.description,
                price=row.price,
                currency=row.currency,
                raw_fields=[raw_field.model_dump() for raw_field in scraped.raw_fields],
                row_fields=[row_field.model_dump() for row_field in row.row_fields],
                created_at=written_at,
            ),
        )
        await self.__read_repository.add(
            session=session,
            instance=Read(
                product_id=product_id,
                snapshot_id=snapshot.id,
                scan_id=scan_id,
                read_at=written_at,
            ),
        )

    async def __complete_scan(
        self, *, scan_id: int, status: ScanStatus, stats: TargetScanStats
    ) -> None:
        async with self.__session_factory() as session:
            scan = await self.__scan_repository.get_by_id(
                session=session, row_id=scan_id
            )
            if scan is None:
                raise StorageError(f"Scan {scan_id} is gone")
            await self.__scan_repository.complete(
                session=session,
                scan=scan,
                status=status,
                stats=stats.model_dump(mode="json"),
                finished_at=self.__now(),
            )
            await session.commit()
        logger.info(
            "Target scan finished: scan_id=%d status=%s pages_read=%d rows_seen=%d"
            " new_products=%d seen_products=%d snapshots_written=%d"
            " details_fetched=%d skipped_rows=%s errors=%d elapsed_seconds=%.1f",
            scan_id,
            status,
            stats.pages_read,
            stats.rows_seen,
            stats.new_products,
            stats.seen_products,
            stats.snapshots_written,
            stats.details_fetched,
            stats.skipped_rows,
            len(stats.errors),
            stats.elapsed_seconds,
        )

    async def __complete_failed_scan(
        self, *, scan_id: int, stats: TargetScanStats
    ) -> None:
        """Best effort, in a fresh session: the database itself may be what broke."""
        try:
            await self.__complete_scan(
                scan_id=scan_id, status=ScanStatus.FAILED, stats=stats
            )
        except Exception as exc:
            handle_error(exc)
