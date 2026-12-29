"""Reads every list page of a scan before any detail page is fetched."""

import logging
from contextlib import aclosing
from dataclasses import dataclass

from src.app.active_scan import ActiveScan
from src.app.scan_recorder import ScanRecorder
from src.db import ScanStatus
from src.products import ListingRow
from src.scrapers.protocols import ListingPage, ScraperProtocol

logger = logging.getLogger(__name__)

MAX_PAGES = 20
# A row already seen in this scan: newer ads pushed it onto a later page.
SKIP_DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True, kw_only=True)
class ListingResult:
    # Each ad once.
    rows: tuple[ListingRow, ...]
    # Failed when no list page was read, partial when a later one failed.
    status: ScanStatus


async def read_listing(
    *, scan: ActiveScan, scraper: ScraperProtocol, recorder: ScanRecorder
) -> ListingResult:
    """Read up to the scan's page limit, its progress recorded after every page.

    A failure is saved as the scan's error and ends the read, never raised.
    """
    rows: dict[str, ListingRow] = {}
    status = ScanStatus.FINISHED
    try:
        async with aclosing(
            scraper.list_pages(
                target=scan.request.target, max_pages=scan.request.page_limit
            )
        ) as pages:
            async for page in pages:
                count_page(scan=scan, page=page, rows=rows)
                logger.info(
                    "Scan list page read: scan_id=%d page=%d/%d rows=%d",
                    scan.scan_id,
                    scan.counts.pages_read,
                    scan.counts.page_count,
                    len(page.rows),
                )
                await recorder.write_progress(scan)
    except Exception as error:
        await recorder.save_error(scan=scan, error=error)
        status = ScanStatus.PARTIAL if scan.counts.pages_read else ScanStatus.FAILED
    return ListingResult(rows=tuple(rows.values()), status=status)


def count_page(
    *, scan: ActiveScan, page: ListingPage, rows: dict[str, ListingRow]
) -> None:
    """Add the page's new ads to `rows`, by source id, and the page to the scan's counts."""
    new_rows = {row.source_id: row for row in page.rows if row.source_id not in rows}
    rows |= new_rows
    skipped_rows = dict(scan.counts.skipped_rows)
    duplicate_count = len(page.rows) - len(new_rows)
    page_skips = page.skipped_rows | (
        {SKIP_DUPLICATE: duplicate_count} if duplicate_count else {}
    )
    for reason, count in page_skips.items():
        skipped_rows[reason] = skipped_rows.get(reason, 0) + count
    pages_read = scan.counts.pages_read + 1
    page_count = min(page.total_pages, scan.request.page_limit)
    scan.counts = scan.counts.model_copy(
        update={
            "pages_read": pages_read,
            "page_count": page_count,
            "rows_seen": len(rows) + sum(skipped_rows.values()),
            "skipped_rows": skipped_rows,
        }
    )
    if pages_read < page_count:
        scan.activity = f"listing page {pages_read + 1}/{page_count}"
