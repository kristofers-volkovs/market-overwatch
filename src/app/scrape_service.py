"""Queues a scrape behind the other scans and hands its CSV to the notifier."""

import logging
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial

from src.app.csv_export import build_csv_file, csv_filename_stem, products_to_csv
from src.app.dto import CsvFile, FilterForm, ScanStats, ScrapeStarted
from src.app.listing import error_line, read_listing
from src.app.protocols import ScrapeNotifierProtocol
from src.app.scan_common import MAX_PAGES, filter_lines, filters_log_text, utc_now
from src.app.scan_queue import ScanQueue
from src.app.scraper_registry import ScraperRegistry
from src.app.target_resolver import TargetResolver
from src.configs import error_context, handle_error
from src.products import FilterValue, Product
from src.scrapers.protocols import ScanTarget, ScraperProtocol

logger = logging.getLogger(__name__)

# One list page plus up to 30 product pages.
ESTIMATED_REQUESTS_PER_PAGE = 31


class ScrapeService:
    def __init__(
        self,
        *,
        scraper: ScraperProtocol,
        scraper_registry: ScraperRegistry,
        target_resolver: TargetResolver,
        scan_queue: ScanQueue,
        notifier: ScrapeNotifierProtocol,
        request_delay_seconds: float,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__scraper = scraper
        self.__scraper_registry = scraper_registry
        self.__target_resolver = target_resolver
        self.__scan_queue = scan_queue
        self.__notifier = notifier
        self.__request_delay_seconds = request_delay_seconds
        self.__now = now
        self.__monotonic = monotonic

    async def describe_filters(
        self, *, url: str | None, search: str | None
    ) -> FilterForm:
        """The filters the target offers; none for a search."""
        return await self.__target_resolver.describe_filters(url=url, search=search)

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
        scans_ahead = self.__scan_queue.submit(
            job=partial(
                self.__scrape_and_notify,
                target=target,
                page_limit=page_limit,
                channel_id=channel_id,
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
            scans_ahead=scans_ahead,
        )

    async def __scrape_and_notify(
        self, *, target: ScanTarget, page_limit: int, channel_id: int
    ) -> None:
        try:
            stats, csv_file = await self.__scrape(target=target, page_limit=page_limit)
        except Exception as exc:
            handle_error(exc)
            try:
                await self.__notifier.scrape_failed(channel_id=channel_id)
            except Exception as notify_exc:
                handle_error(notify_exc)
            return
        await self.__post_result(channel_id=channel_id, stats=stats, csv_file=csv_file)

    async def __post_result(
        self, *, channel_id: int, stats: ScanStats, csv_file: CsvFile | None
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
        except Exception as exc:
            handle_error(exc)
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
        except Exception as exc:
            handle_error(exc)

    async def __scrape(
        self, *, target: ScanTarget, page_limit: int
    ) -> tuple[ScanStats, CsvFile | None]:
        logger.info(
            "Scrape started: target=%s page_limit=%d search=%s filters=%s",
            target.display_url,
            page_limit,
            repr(target.search) if target.search else "none",
            filters_log_text(target=target),
        )
        started_at = self.__monotonic()
        products: list[Product] = []
        # All list pages first, so the list cannot shift between pages while
        # details are fetched.
        listing = await read_listing(
            scraper=self.__scraper, target=target, page_limit=page_limit
        )
        errors = [listing.error] if listing.error is not None else []
        for row in listing.rows:
            try:
                with error_context("fetching an ad", url=row.url):
                    scraped = await self.__scraper.fetch_product(
                        row=row, scraped_at=self.__now()
                    )
                with error_context("typing an ad", url=row.url):
                    product = self.__scraper_registry.to_product(scraped=scraped)
            except Exception as exc:
                handle_error(exc)
                errors.append(error_line(exc))
                continue
            products.append(product)
        stats = ScanStats(
            target_url=target.display_url,
            pages_read=listing.pages_read,
            rows_seen=listing.rows_seen,
            products_fetched=len(products),
            skipped_rows=listing.skipped_rows,
            errors=tuple(errors),
            elapsed_seconds=self.__monotonic() - started_at,
            partial=listing.error is not None,
            search=target.search,
            filter_lines=filter_lines(target=target),
        )
        logger.info(
            "Scrape finished: target=%s pages_read=%d rows_seen=%d"
            " products_fetched=%d skipped_rows=%s errors=%d partial=%s"
            " elapsed_seconds=%.1f",
            stats.target_url,
            stats.pages_read,
            stats.rows_seen,
            stats.products_fetched,
            stats.skipped_rows,
            len(stats.errors),
            stats.partial,
            stats.elapsed_seconds,
        )
        if not products:
            return stats, None
        filename_stem = csv_filename_stem(
            source=target.source,
            category_path=target.category_path,
            label=None,
            now=self.__now(),
        )
        csv_file = build_csv_file(
            content=products_to_csv(products=products), filename_stem=filename_stem
        )
        return stats, csv_file
