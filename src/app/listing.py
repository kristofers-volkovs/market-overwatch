"""Reads every list page of a scan before any detail page is fetched."""

import logging
from collections import Counter
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime

from src.app.active_scan import ActiveScan
from src.app.scan_recorder import ScanRecorder
from src.configs import describe_exception, without_home_directory
from src.db import ScanStatus
from src.products import ListingRow
from src.scrapers.protocols import ListingPage, ScraperProtocol

logger = logging.getLogger(__name__)

MAX_PAGES = 20
# A row already seen in this scan: newer ads pushed it onto a later page.
SKIP_DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True, kw_only=True)
class SeenRow:
    row: ListingRow
    seen_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class ListingResult:
    # Each ad once, as it was first seen.
    rows: tuple[SeenRow, ...]
    # Failed when no list page was read, partial when a later one failed.
    status: ScanStatus
    # The `error_line` of what ended the read early.
    error: str | None


def error_line(error: Exception) -> str:
    """The error in one line, as it is posted in the channel."""
    return " ".join(without_home_directory(describe_exception(error)).split())


async def read_listing(
    *,
    scan: ActiveScan,
    scraper: ScraperProtocol,
    recorder: ScanRecorder,
    now: Callable[[], datetime],
) -> ListingResult:
    """Read up to the scan's page limit, its progress recorded after every page.

    A failure is saved as the scan's error and ends the read, never raised.
    """
    rows: dict[str, SeenRow] = {}
    status = ScanStatus.FINISHED
    listing_error: str | None = None
    try:
        async with aclosing(
            scraper.list_pages(
                target=scan.request.target, max_pages=scan.request.page_limit
            )
        ) as pages:
            async for page in pages:
                count_page(scan=scan, page=page, rows=rows, seen_at=now())
                logger.info(
                    "Scan list page read: scan_id=%d page=%d/%d rows=%d",
                    scan.scan_id,
                    scan.counts.pages_read,
                    scan.counts.page_count,
                    len(page.rows),
                )
                await recorder.write_progress(scan)
    except Exception as error:
        listing_error = error_line(error)
        await recorder.save_error(scan=scan, error=error)
        status = ScanStatus.PARTIAL if scan.counts.pages_read else ScanStatus.FAILED
    return ListingResult(rows=tuple(rows.values()), status=status, error=listing_error)


def count_page(
    *,
    scan: ActiveScan,
    page: ListingPage,
    rows: dict[str, SeenRow],
    seen_at: datetime,
) -> None:
    """Add the page's new ads to `rows`, by source id, and the page to the scan's counts."""
    skipped_rows = Counter(scan.counts.skipped_rows)
    skipped_rows.update(page.skipped_rows)
    for row in page.rows:
        if row.source_id in rows:
            skipped_rows[SKIP_DUPLICATE] += 1
        else:
            rows[row.source_id] = SeenRow(row=row, seen_at=seen_at)
    pages_read = scan.counts.pages_read + 1
    page_count = min(page.total_pages, scan.request.page_limit)
    scan.counts = scan.counts.model_copy(
        update={
            "pages_read": pages_read,
            "page_count": page_count,
            "rows_seen": len(rows) + skipped_rows.total(),
            "skipped_rows": dict(skipped_rows),
        }
    )
    if pages_read < page_count:
        scan.activity = f"listing page {pages_read + 1}/{page_count}"
