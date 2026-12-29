"""Gives a scrape to the scan pool and hands its CSV to the notifier."""

from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial

from src.app.active_scan import ActiveScan, ScanRequest
from src.app.clock import utc_now
from src.app.csv_export import build_products_csv
from src.app.dto import CsvFile, FilterForm, ScrapeStarted, ScrapeStats
from src.app.listing import MAX_PAGES, SeenRow, read_listing
from src.app.protocols import ScrapeNotifierProtocol
from src.app.scan_pool import ScanPool
from src.app.scan_recorder import ScanRecorder
from src.app.scraper_registry import ScraperRegistry
from src.app.target_resolver import TargetResolver
from src.app.target_text import filter_lines
from src.configs import describe_exception, error_context
from src.db import ScanKind, ScanStatus
from src.products import FilterValue, Product
from src.scrapers.protocols import ScraperProtocol

# One list page plus up to 30 product pages.
ESTIMATED_REQUESTS_PER_PAGE = 31


class ScrapeService:
    def __init__(
        self,
        *,
        scraper: ScraperProtocol,
        scraper_registry: ScraperRegistry,
        target_resolver: TargetResolver,
        scan_pool: ScanPool,
        recorder: ScanRecorder,
        notifier: ScrapeNotifierProtocol,
        request_delay_seconds: float,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__scraper = scraper
        self.__scraper_registry = scraper_registry
        self.__target_resolver = target_resolver
        self.__scan_pool = scan_pool
        self.__recorder = recorder
        self.__notifier = notifier
        self.__request_delay_seconds = request_delay_seconds
        self.__now = now

    async def read_filter_form(
        self, *, url: str | None, search: str | None
    ) -> FilterForm:
        """The filters the target offers; none for a search."""
        return await self.__target_resolver.read_filter_form(url=url, search=search)

    async def start_scrape(
        self,
        *,
        url: str | None,
        search: str | None,
        pages: int,
        channel_id: int,
        filters: Sequence[FilterValue] = (),
    ) -> ScrapeStarted:
        """Validate the target and queue the scrape; the notifier gets the result."""
        target = self.__target_resolver.resolve(url=url, search=search, filters=filters)
        page_limit = min(pages, MAX_PAGES)
        submitted = await self.__scan_pool.submit(
            ScanRequest(
                target=target,
                target_id=None,
                kind=ScanKind.MANUAL,
                page_limit=page_limit,
                work=partial(self.__scrape_and_notify, channel_id=channel_id),
            )
        )
        return ScrapeStarted(
            target_url=target.display_url,
            pages=page_limit,
            estimated_seconds=page_limit
            * ESTIMATED_REQUESTS_PER_PAGE
            * self.__request_delay_seconds,
            search=target.search,
            filter_lines=filter_lines(target=target),
            scans_ahead=submitted.scans_ahead,
            other_scans_running=submitted.other_scans_running,
        )

    async def __scrape_and_notify(
        self, scan: ActiveScan, *, channel_id: int
    ) -> ScanStatus:
        try:
            listing = await read_listing(
                scan=scan,
                scraper=self.__scraper,
                recorder=self.__recorder,
                now=self.__now,
            )
            products, errors = await self.__fetch_products(scan=scan, rows=listing.rows)
            if listing.error is not None:
                errors.insert(0, listing.error)
            scan.activity = "finishing"
            stats = scrape_stats(
                scan=scan,
                products_fetched=len(products),
                errors=errors,
                is_partial=listing.status is not ScanStatus.FINISHED,
            )
            target = scan.request.target
            csv_file = build_products_csv(
                products=products,
                source=target.source,
                category_path=target.category_path,
                csv_kind=None,
                now=self.__now(),
            )
        except Exception:
            try:
                await self.__notifier.scrape_failed(channel_id=channel_id)
            except Exception as error:
                await self.__recorder.save_error(scan=scan, error=error)
            raise
        await self.__post_result(
            scan=scan, channel_id=channel_id, stats=stats, csv_file=csv_file
        )
        return listing.status

    async def __post_result(
        self,
        *,
        scan: ActiveScan,
        channel_id: int,
        stats: ScrapeStats,
        csv_file: CsvFile | None,
    ) -> None:
        """Post the result; if that fails with a CSV, post once more without it."""
        csv_filename = csv_file.filename if csv_file is not None else None
        try:
            with error_context(
                "posting the scrape result",
                channel_id=channel_id,
                target_url=stats.target_url,
                products_fetched=stats.products_fetched,
                csv_file=csv_filename,
            ):
                await self.__notifier.scrape_finished(
                    channel_id=channel_id, stats=stats, csv_file=csv_file
                )
            return
        except Exception as error:
            await self.__recorder.save_error(scan=scan, error=error)
        if csv_file is None:
            return
        try:
            with error_context(
                "posting the scrape result without its CSV",
                channel_id=channel_id,
                csv_file=csv_filename,
            ):
                await self.__notifier.scrape_finished(
                    channel_id=channel_id,
                    stats=stats,
                    csv_file=None,
                    csv_attach_failed=True,
                )
        except Exception as error:
            await self.__recorder.save_error(scan=scan, error=error)

    async def __fetch_products(
        self, *, scan: ActiveScan, rows: Sequence[SeenRow]
    ) -> tuple[list[Product], list[Exception]]:
        """Every ad fetched and typed, and what failed, which is saved already."""
        products: list[Product] = []
        errors: list[Exception] = []
        for number, seen_row in enumerate(rows, start=1):
            row = seen_row.row
            scan.activity = f"fetching details {number}/{len(rows)}"
            try:
                with error_context("fetching an ad", url=row.url):
                    scraped = await self.__scraper.fetch_product(
                        row=row, scraped_at=self.__now()
                    )
                scan.counts = scan.counts.plus(details_fetched=1)
                with error_context("typing an ad", url=row.url):
                    products.append(self.__scraper_registry.to_product(scraped=scraped))
            except Exception as error:
                errors.append(error)
                await self.__recorder.save_error(scan=scan, error=error)
            await self.__recorder.write_progress(scan)
        return products, errors


def error_line(error: Exception) -> str:
    """The error in one line: its description with whitespace collapsed."""
    return " ".join(describe_exception(error).split())


def scrape_stats(
    *,
    scan: ActiveScan,
    products_fetched: int,
    errors: Sequence[Exception],
    is_partial: bool,
) -> ScrapeStats:
    """What is posted in the channel: only errors of pages, never of the database."""
    target = scan.request.target
    stats = scan.stats()
    return ScrapeStats(
        target_url=target.display_url,
        pages_read=stats.pages_read,
        rows_seen=stats.rows_seen,
        products_fetched=products_fetched,
        skipped_rows=stats.skipped_rows,
        errors=tuple(error_line(error) for error in errors),
        elapsed_seconds=stats.elapsed_seconds,
        partial=is_partial,
        search=target.search,
        filter_lines=filter_lines(target=target),
    )
