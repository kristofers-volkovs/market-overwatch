"""Runs one background scrape at a time and hands its CSV to the notifier."""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from contextlib import aclosing
from datetime import UTC, datetime

from src.app.csv_export import build_csv_file, products_to_csv
from src.app.dto import CsvFile, FilterForm, ScanStats, ScrapeStarted
from src.app.exceptions import (
    FilterFormError,
    InvalidScrapeTargetError,
    ScrapeAlreadyRunningError,
)
from src.app.filter_input import filter_line
from src.app.protocols import ScrapeNotifierProtocol
from src.app.scraper_registry import ScraperRegistry
from src.configs import describe_exception, error_context, handle_error
from src.products import FilterValue, ListingRow, Product
from src.scrapers import ScraperError
from src.scrapers.protocols import ScanTarget, ScraperProtocol

logger = logging.getLogger(__name__)

MAX_PAGES = 20
SCRAPE_TASK_NAME = "scrape"
# A row already seen in this scrape: newer ads pushed it onto a later page.
SKIP_DUPLICATE = "duplicate"
# One list page plus up to 30 product pages.
ESTIMATED_REQUESTS_PER_PAGE = 31
NO_CATEGORY_CSV_NAME = "search"


def utc_now() -> datetime:
    return datetime.now(UTC)


def filter_lines(*, target: ScanTarget) -> tuple[str, ...]:
    return tuple(
        filter_line(filter_value=filter_value) for filter_value in target.filters
    )


def filters_log_text(*, target: ScanTarget) -> str:
    lines = filter_lines(target=target)
    return f"[{'; '.join(lines)}]" if lines else "none"


def error_line(exc: Exception) -> str:
    """One-line summary entry: compose_message() or 'Type: text', whitespace collapsed."""
    return " ".join(describe_exception(exc).split())


class ScrapeService:
    def __init__(
        self,
        *,
        scraper: ScraperProtocol,
        scraper_registry: ScraperRegistry,
        notifier: ScrapeNotifierProtocol,
        request_delay_seconds: float,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__scraper = scraper
        self.__scraper_registry = scraper_registry
        self.__notifier = notifier
        self.__request_delay_seconds = request_delay_seconds
        self.__now = now
        self.__monotonic = monotonic
        self.__task: asyncio.Task[None] | None = None

    async def describe_filters(
        self, *, url: str | None, search: str | None
    ) -> FilterForm:
        """The filters the target offers; none for a search."""
        self.__refuse_while_running()
        target = self.__resolve_target(url=url, search=search)
        try:
            with error_context(
                "reading the filter form", target_url=target.display_url
            ):
                fields = await self.__scraper.describe_filters(target=target)
        except ScraperError as exc:
            raise FilterFormError("could not read the filter form") from exc
        return FilterForm(target_url=target.display_url, fields=tuple(fields))

    async def start_scrape(
        self,
        *,
        url: str | None,
        search: str | None,
        pages: int,
        channel_id: int,
        filters: Sequence[FilterValue] = (),
    ) -> ScrapeStarted:
        """Validate the target and start the scrape in the background; the notifier gets the result."""
        self.__refuse_while_running()
        target = self.__resolve_target(url=url, search=search)
        try:
            target = self.__scraper.with_filters(target=target, filters=filters)
        except ScraperError as exc:
            raise FilterFormError("the filters could not be applied") from exc
        page_limit = min(pages, MAX_PAGES)
        self.__task = asyncio.create_task(
            self.__scrape_and_notify(
                target=target, page_limit=page_limit, channel_id=channel_id
            ),
            name=SCRAPE_TASK_NAME,
        )
        return ScrapeStarted(
            target_url=target.display_url,
            pages=page_limit,
            estimated_seconds=page_limit
            * ESTIMATED_REQUESTS_PER_PAGE
            * self.__request_delay_seconds,
            search=target.search,
            filter_lines=filter_lines(target=target),
        )

    async def close(self) -> None:
        """Cancel a running scrape and wait for it to end."""
        if self.__task is None:
            return
        self.__task.cancel()
        # wait() does not re-raise the task's cancellation but still lets ours through.
        await asyncio.wait([self.__task])

    def __refuse_while_running(self) -> None:
        if self.__task is not None and not self.__task.done():
            raise ScrapeAlreadyRunningError("a scrape is already running")

    def __resolve_target(self, *, url: str | None, search: str | None) -> ScanTarget:
        try:
            return self.__scraper.resolve_target(url=url, search=search)
        except ScraperError as exc:
            raise InvalidScrapeTargetError(exc.msg) from exc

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
        rows: list[ListingRow] = []
        products: list[Product] = []
        errors: list[str] = []
        skipped_rows: dict[str, int] = {}
        seen_source_ids: set[str] = set()
        pages_read = 0
        rows_seen = 0
        partial = False
        # All list pages first, so the list cannot shift between pages while
        # details are fetched.
        try:
            async with aclosing(
                self.__scraper.list_pages(target=target, max_pages=page_limit)
            ) as pages:
                async for page in pages:
                    pages_read += 1
                    rows_seen += len(page.rows) + sum(page.skipped_rows.values())
                    for reason, skipped_count in page.skipped_rows.items():
                        skipped_rows[reason] = (
                            skipped_rows.get(reason, 0) + skipped_count
                        )
                    for row in page.rows:
                        if row.source_id in seen_source_ids:
                            skipped_rows[SKIP_DUPLICATE] = (
                                skipped_rows.get(SKIP_DUPLICATE, 0) + 1
                            )
                            continue
                        seen_source_ids.add(row.source_id)
                        rows.append(row)
        except Exception as exc:
            handle_error(exc)
            errors.append(error_line(exc))
            partial = True
        for row in rows:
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
            pages_read=pages_read,
            rows_seen=rows_seen,
            products_fetched=len(products),
            skipped_rows=skipped_rows,
            errors=tuple(errors),
            elapsed_seconds=self.__monotonic() - started_at,
            partial=partial,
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
        category_name = (
            target.category_path.rsplit("/", maxsplit=1)[-1] or NO_CATEGORY_CSV_NAME
        )
        filename_stem = f"{target.source}-{category_name}-{self.__now():%Y%m%d-%H%M%S}"
        csv_file = build_csv_file(
            content=products_to_csv(products=products), filename_stem=filename_stem
        )
        return stats, csv_file
