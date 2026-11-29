"""Runs one background scrape at a time and hands its CSV to the notifier."""

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

from src.app.csv_export import build_csv_file, products_to_csv
from src.app.dto import CsvFile, ScanStats, ScrapeStarted
from src.app.exceptions import InvalidScrapeUrlError, ScrapeAlreadyRunningError
from src.app.protocols import ScrapeNotifierProtocol
from src.configs import handle_error
from src.products import ScrapedProduct
from src.scrapers import ScraperError
from src.scrapers.protocols import ScanTarget, ScraperProtocol

logger = logging.getLogger(__name__)

MAX_PAGES = 20
SCRAPE_TASK_NAME = "scrape"
# A row already seen in this scrape: newer ads pushed it onto a later page.
SKIP_DUPLICATE = "duplicate"
# One list page plus up to 30 product pages.
ESTIMATED_REQUESTS_PER_PAGE = 31


def utc_now() -> datetime:
    return datetime.now(UTC)


class ScrapeService:
    def __init__(
        self,
        *,
        scraper: ScraperProtocol,
        notifier: ScrapeNotifierProtocol,
        request_delay_seconds: float,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__scraper = scraper
        self.__notifier = notifier
        self.__request_delay_seconds = request_delay_seconds
        self.__now = now
        self.__monotonic = monotonic
        self.__task: asyncio.Task[None] | None = None

    async def start_scrape(
        self, *, url: str, pages: int, channel_id: int
    ) -> ScrapeStarted:
        """Validate the URL and start the scrape in the background; the notifier gets the result."""
        if self.__task is not None and not self.__task.done():
            raise ScrapeAlreadyRunningError("a scrape is already running")
        try:
            target = self.__scraper.resolve_target(url=url)
        except ScraperError as exc:
            raise InvalidScrapeUrlError(exc.msg) from exc
        page_limit = min(pages, MAX_PAGES)
        self.__task = asyncio.create_task(
            self.__run(target=target, page_limit=page_limit, channel_id=channel_id),
            name=SCRAPE_TASK_NAME,
        )
        return ScrapeStarted(
            target_url=target.display_url,
            pages=page_limit,
            estimated_seconds=page_limit
            * ESTIMATED_REQUESTS_PER_PAGE
            * self.__request_delay_seconds,
        )

    async def close(self) -> None:
        """Cancel a running scrape and wait for it to end."""
        if self.__task is None:
            return
        self.__task.cancel()
        # wait() does not re-raise the task's cancellation but still lets ours through.
        await asyncio.wait([self.__task])

    async def __run(
        self, *, target: ScanTarget, page_limit: int, channel_id: int
    ) -> None:
        try:
            stats, csv_file = await self.__scrape(target=target, page_limit=page_limit)
            await self.__notifier.scrape_finished(
                channel_id=channel_id, stats=stats, csv_file=csv_file
            )
        except Exception as exc:
            handle_error(exc)
            try:
                await self.__notifier.scrape_failed(channel_id=channel_id)
            except Exception as notify_exc:
                handle_error(notify_exc)

    async def __scrape(
        self, *, target: ScanTarget, page_limit: int
    ) -> tuple[ScanStats, CsvFile | None]:
        logger.info(
            "Scrape started: target=%s page_limit=%d", target.display_url, page_limit
        )
        started_at = self.__monotonic()
        products: list[ScrapedProduct] = []
        errors: list[str] = []
        skipped_rows: dict[str, int] = {}
        seen_source_ids: set[str] = set()
        pages_read = 0
        rows_seen = 0
        partial = False
        try:
            async for page in self.__scraper.list_pages(
                target=target, max_pages=page_limit
            ):
                pages_read += 1
                rows_seen += len(page.rows) + sum(page.skipped_rows.values())
                for reason, skipped_count in page.skipped_rows.items():
                    skipped_rows[reason] = skipped_rows.get(reason, 0) + skipped_count
                for row in page.rows:
                    if row.source_id in seen_source_ids:
                        skipped_rows[SKIP_DUPLICATE] = (
                            skipped_rows.get(SKIP_DUPLICATE, 0) + 1
                        )
                        continue
                    seen_source_ids.add(row.source_id)
                    try:
                        product = await self.__scraper.fetch_product(
                            row=row, scraped_at=self.__now()
                        )
                    except ScraperError as exc:
                        handle_error(exc)
                        errors.append(exc.compose_message())
                        continue
                    products.append(product)
        # Only a failing list page lands here; product failures are caught above.
        except ScraperError as exc:
            handle_error(exc)
            errors.append(exc.compose_message())
            partial = True
        stats = ScanStats(
            target_url=target.display_url,
            pages_read=pages_read,
            rows_seen=rows_seen,
            products_fetched=len(products),
            skipped_rows=skipped_rows,
            errors=tuple(errors),
            elapsed_seconds=self.__monotonic() - started_at,
            partial=partial,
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
        category_name = target.category_path.rsplit("/", maxsplit=1)[-1]
        filename_stem = f"{target.source}-{category_name}-{self.__now():%Y%m%d-%H%M%S}"
        csv_file = build_csv_file(
            content=products_to_csv(products=products), filename_stem=filename_stem
        )
        return stats, csv_file
