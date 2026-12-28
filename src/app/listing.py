"""Reads every list page of one target before any detail page is fetched."""

from collections import Counter
from contextlib import aclosing

from pydantic import BaseModel, ConfigDict

from src.configs import describe_exception, handle_error
from src.products import ListingRow
from src.scrapers.protocols import ScanTarget, ScraperProtocol

MAX_PAGES = 20
# A row already seen in this scan: newer ads pushed it onto a later page.
SKIP_DUPLICATE = "duplicate"


def error_line(exception: Exception) -> str:
    """One-line summary entry: compose_message() or 'Type: text', whitespace collapsed."""
    return " ".join(describe_exception(exception).split())


class ListingResult(BaseModel):
    """The rows of one listing read, each ad once."""

    model_config = ConfigDict(frozen=True)

    rows: tuple[ListingRow, ...]
    pages_read: int
    # Kept rows plus skipped rows.
    rows_seen: int
    skipped_rows: dict[str, int]
    # The error line of the exception that ended the listing early.
    error: str | None


async def read_listing(
    *, scraper: ScraperProtocol, target: ScanTarget, page_limit: int
) -> ListingResult:
    """Read up to `page_limit` pages; a failure is logged and ends the read, never raised."""
    rows: list[ListingRow] = []
    skipped_rows: Counter[str] = Counter()
    seen_source_ids: set[str] = set()
    pages_read = 0
    error: str | None = None
    try:
        async with aclosing(
            scraper.list_pages(target=target, max_pages=page_limit)
        ) as pages:
            async for page in pages:
                pages_read += 1
                skipped_rows.update(page.skipped_rows)
                for row in page.rows:
                    if row.source_id in seen_source_ids:
                        skipped_rows[SKIP_DUPLICATE] += 1
                        continue
                    seen_source_ids.add(row.source_id)
                    rows.append(row)
    except Exception as exception:
        handle_error(exception)
        error = error_line(exception)
    return ListingResult(
        rows=tuple(rows),
        pages_read=pages_read,
        rows_seen=len(rows) + skipped_rows.total(),
        skipped_rows=dict(skipped_rows),
        error=error,
    )
