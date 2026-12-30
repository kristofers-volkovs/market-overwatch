"""One scan of one stored target: a read per ad, a snapshot only when its list row changed."""

import asyncio
from collections.abc import Callable
from datetime import datetime
from weakref import WeakValueDictionary

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.active_scan import ActiveScan, ScanRequest
from src.app.clock import utc_now
from src.app.dto import ScanCounts
from src.app.listing import MAX_PAGES, SeenRow, read_listing
from src.app.row_change import row_changed
from src.app.scan_recorder import ScanRecorder
from src.configs import error_context
from src.db import Read, ScanKind, ScanStatus, Snapshot, StoredProduct
from src.db.repositories.protocols import (
    OverwatchTargetRepositoryProtocol,
    ProductRepositoryProtocol,
    ReadRepositoryProtocol,
    SnapshotRepositoryProtocol,
)
from src.products import ListingRow, RawField, ScrapedProduct
from src.scrapers.protocols import ScanTarget, ScraperProtocol

SHALLOW_SCAN_PAGES = 1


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
        recorder: ScanRecorder,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__scraper = scraper
        self.__target_repository = target_repository
        self.__product_repository = product_repository
        self.__snapshot_repository = snapshot_repository
        self.__read_repository = read_repository
        self.__recorder = recorder
        # Weak, so a lock lasts only while a scan uses it.
        self.__product_locks: WeakValueDictionary[tuple[str, str], asyncio.Lock] = (
            WeakValueDictionary()
        )
        self.__now = now

    async def scan_stored_target(self, scan: ActiveScan) -> ScanStatus | None:
        """The whole scan; None when the target was removed while the scan waited."""
        target_id = scan.request.target_id
        if target_id is None:
            raise ValueError(f"scan {scan.scan_id} is of no stored target")
        async with self.__session_factory() as session:
            target = await self.__target_repository.get_active(
                session=session, target_id=target_id
            )
        if target is None:
            return None
        listing = await read_listing(
            scan=scan, scraper=self.__scraper, recorder=self.__recorder, now=self.__now
        )
        for number, seen_row in enumerate(listing.rows, start=1):
            scan.activity = f"fetching details {number}/{len(listing.rows)}"
            async with self.__product_lock(row=seen_row.row):
                await self.__store_row(seen_row=seen_row, scan=scan)
        return listing.status

    def __product_lock(self, *, row: ListingRow) -> asyncio.Lock:
        """Held from looking an ad up to storing it: two targets may both list it, and
        their scans run side by side."""
        key = (row.source, row.source_id)
        lock = self.__product_locks.get(key)
        if lock is None:
            lock = self.__product_locks[key] = asyncio.Lock()
        return lock

    async def __store_row(self, *, seen_row: SeenRow, scan: ActiveScan) -> None:
        """Look up, fetch with no session open, then write and commit this one ad."""
        row = seen_row.row
        async with self.__session_factory() as session:
            product = await self.__product_repository.get_by_source_id(
                session=session, source=row.source, source_id=row.source_id
            )
            latest_snapshot = None
            if product is not None:
                latest_snapshot = await self.__snapshot_repository.get_latest(
                    session=session, product_id=product.id
                )
            needs_snapshot = latest_snapshot is None or await self.__needs_snapshot(
                session=session, seen_row=seen_row, latest_snapshot=latest_snapshot
            )
        counts = scan.counts
        if product is not None:
            counts = counts.plus(seen_products=1)
        if latest_snapshot is not None and not needs_snapshot:
            await self.__store_read(
                snapshot=latest_snapshot, seen_row=seen_row, scan=scan, counts=counts
            )
            return
        try:
            with error_context("fetching an ad", url=row.url):
                scraped = await self.__scraper.fetch_product(
                    row=row, scraped_at=self.__now()
                )
        except Exception as error:
            await self.__recorder.save_error(scan=scan, error=error)
            if latest_snapshot is None:
                scan.counts = counts
                await self.__recorder.write_progress(scan)
            else:
                await self.__store_read(
                    snapshot=latest_snapshot,
                    seen_row=seen_row,
                    scan=scan,
                    counts=counts,
                )
            return
        await self.__store_snapshot(
            product_id=None if product is None else product.id,
            seen_row=seen_row,
            scraped=scraped,
            scan=scan,
            counts=counts.plus(
                details_fetched=1,
                snapshots_written=1,
                new_products=1 if product is None else 0,
            ),
        )

    async def __needs_snapshot(
        self, *, session: AsyncSession, seen_row: SeenRow, latest_snapshot: Snapshot
    ) -> bool:
        """The row differs from what is stored, and no scan has seen the ad since."""
        if not row_changed(
            row=seen_row.row,
            snapshot_price=latest_snapshot.price,
            snapshot_currency=latest_snapshot.currency,
            snapshot_row_fields=[
                RawField.model_validate(row_field)
                for row_field in latest_snapshot.row_fields
            ],
        ):
            return False
        last_read_at = await self.__read_repository.last_read_at(
            session=session, product_id=latest_snapshot.product_id
        )
        return last_read_at is None or last_read_at <= seen_row.seen_at

    async def __store_read(
        self,
        *,
        snapshot: Snapshot,
        seen_row: SeenRow,
        scan: ActiveScan,
        counts: ScanCounts,
    ) -> None:
        async with self.__session_factory() as session:
            await self.__add_read(
                session=session,
                snapshot=snapshot,
                scan_id=scan.scan_id,
                read_at=seen_row.seen_at,
            )
            await self.__commit_ad(session=session, scan=scan, counts=counts)

    async def __add_read(
        self,
        *,
        session: AsyncSession,
        snapshot: Snapshot,
        scan_id: int,
        read_at: datetime,
    ) -> None:
        await self.__read_repository.add(
            session=session,
            instance=Read(
                product_id=snapshot.product_id,
                snapshot_id=snapshot.id,
                scan_id=scan_id,
                read_at=read_at,
            ),
        )

    async def __store_snapshot(
        self,
        *,
        product_id: int | None,
        seen_row: SeenRow,
        scraped: ScrapedProduct,
        scan: ActiveScan,
        counts: ScanCounts,
    ) -> None:
        """Title, price and row fields from the list row; description and raw fields from the detail page."""
        row = seen_row.row
        written_at = self.__now()
        async with self.__session_factory() as session:
            if product_id is None:
                product = await self.__product_repository.add(
                    session=session,
                    instance=StoredProduct(
                        source=scraped.source,
                        source_id=scraped.source_id,
                        url=scraped.url,
                        category_path=scraped.category_path,
                        first_seen_at=seen_row.seen_at,
                    ),
                )
                product_id = product.id
            snapshot = await self.__snapshot_repository.add(
                session=session,
                instance=Snapshot(
                    product_id=product_id,
                    title=row.title,
                    description=scraped.description,
                    price=row.price,
                    currency=row.currency,
                    raw_fields=[
                        raw_field.model_dump() for raw_field in scraped.raw_fields
                    ],
                    row_fields=[row_field.model_dump() for row_field in row.row_fields],
                    created_at=written_at,
                ),
            )
            await self.__add_read(
                session=session,
                snapshot=snapshot,
                scan_id=scan.scan_id,
                read_at=seen_row.seen_at,
            )
            await self.__commit_ad(session=session, scan=scan, counts=counts)

    async def __commit_ad(
        self, *, session: AsyncSession, scan: ActiveScan, counts: ScanCounts
    ) -> None:
        """Commit the ad together with the scan's progress, or neither."""
        await self.__recorder.write_counts(session=session, scan=scan, counts=counts)
        await session.commit()
        scan.counts = counts


def target_scan_request(
    *,
    target: ScanTarget,
    target_id: int,
    kind: ScanKind,
    target_scan_service: TargetScanService,
) -> ScanRequest:
    """A scan of a stored target: page 1 when shallow, else every page up to the cap."""
    return ScanRequest(
        target=target,
        target_id=target_id,
        kind=kind,
        page_limit=SHALLOW_SCAN_PAGES if kind is ScanKind.SHALLOW else MAX_PAGES,
        work=target_scan_service.scan_stored_target,
    )
