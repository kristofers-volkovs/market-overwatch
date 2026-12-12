"""Reads every list page of one target before any detail page is fetched."""

from contextlib import aclosing

from pydantic import BaseModel, ConfigDict

from src.configs import describe_exception, handle_error
from src.products import ListingRow
from src.scrapers.protocols import ScanTarget, ScraperProtocol

MAX_PAGES = 20
# A row already seen in this scan: newer ads pushed it onto a later page.
SKIP_DUPLICATE = "duplicate"


def error_line(exc: Exception) -> str:
    """One-line summary entry: compose_message() or 'Type: text', whitespace collapsed."""
    return " ".join(describe_exception(exc).split())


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
    skipped_rows: dict[str, int] = {}
    seen_source_ids: set[str] = set()
    pages_read = 0
    rows_seen = 0
    error: str | None = None
    try:
        async with aclosing(
            scraper.list_pages(target=target, max_pages=page_limit)
        ) as pages:
            async for page in pages:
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
                    rows.append(row)
    except Exception as exc:
        handle_error(exc)
        error = error_line(exc)
    return ListingResult(
        rows=tuple(rows),
        pages_read=pages_read,
        rows_seen=rows_seen,
        skipped_rows=skipped_rows,
        error=error,
    )
