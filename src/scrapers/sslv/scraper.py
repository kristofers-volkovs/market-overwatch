"""ss.lv implementation of ScraperProtocol: list pages and detail pages via the client."""

import logging
from collections.abc import AsyncGenerator
from datetime import datetime

from src.products import FilterField
from src.products.models import ListingRow, ScrapedProduct
from src.scrapers.protocols import ListingPage, ScanTarget
from src.scrapers.sslv.detail_parser import parse_detail_page
from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.filter_form import parse_filter_form
from src.scrapers.sslv.list_parser import (
    SSLV_SOURCE,
    parse_listing_rows,
    parse_total_pages,
)
from src.scrapers.sslv.protocols import SslvClientProtocol
from src.scrapers.sslv.urls import (
    category_path_from_detail_url,
    list_page_url,
    resolve_target,
)

logger = logging.getLogger(__name__)


def log_early_end(
    *, page_url: str, reason: str, pages_read: int, total_pages: int
) -> None:
    logger.info(
        "List ended early: %s %s, %d of %d pages read",
        page_url,
        reason,
        pages_read,
        total_pages,
    )


class SslvScraper:
    source: str = SSLV_SOURCE

    def __init__(self, *, client: SslvClientProtocol) -> None:
        self.__client = client

    def resolve_target(self, *, url: str | None, query: str | None) -> ScanTarget:
        return resolve_target(url=url, query=query)

    async def describe_filters(self, *, target: ScanTarget) -> list[FilterField]:
        """Read the category page's filter form; search results are not filtered by ss.lv."""
        if target.query:
            return []
        page_url = list_page_url(target=target, page_number=1)
        html = await self.__client.fetch(url=page_url)
        return list(parse_filter_form(html=html, page_url=page_url).fields)

    async def list_pages(
        self, *, target: ScanTarget, max_pages: int
    ) -> AsyncGenerator[ListingPage]:
        """Yield pages 1 to min(max_pages, total); page 1's HTML also gives the total.

        A later page that redirects, or a later search page with no rows, ends the list.
        """
        first_url = list_page_url(target=target, page_number=1)
        first_html = await self.__client.fetch(url=first_url)
        total_pages = parse_total_pages(html=first_html)
        yield self.__listing_page(
            html=first_html, page_url=first_url, page_number=1, total_pages=total_pages
        )
        for page_number in range(2, min(max_pages, total_pages) + 1):
            page_url = list_page_url(target=target, page_number=page_number)
            try:
                html = await self.__client.fetch(url=page_url)
            except SslvError as exc:
                if not exc.redirected:
                    raise
                # The list shrank since page 1 (sslv_site.md "Pagination").
                log_early_end(
                    page_url=page_url,
                    reason="redirected",
                    pages_read=page_number - 1,
                    total_pages=total_pages,
                )
                return
            page = self.__listing_page(
                html=html,
                page_url=page_url,
                page_number=page_number,
                total_pages=total_pages,
            )
            if target.query and not page.rows and not page.skipped_rows:
                # A search page past the last is empty, not a redirect (sslv_site.md "Pagination").
                log_early_end(
                    page_url=page_url,
                    reason="had no rows",
                    pages_read=page_number - 1,
                    total_pages=total_pages,
                )
                return
            yield page

    async def fetch_product(
        self, *, row: ListingRow, scraped_at: datetime
    ) -> ScrapedProduct:
        # Before the fetch, so a malformed URL costs no request.
        category_path = category_path_from_detail_url(url=row.url)
        html = await self.__client.fetch(url=row.url)
        detail = parse_detail_page(html=html, page_url=row.url)
        return ScrapedProduct(
            source=SSLV_SOURCE,
            source_id=row.source_id,
            url=row.url,
            category_path=category_path,
            title=row.title,
            description=detail.description,
            price=detail.price,
            currency=detail.currency,
            raw_fields=detail.raw_fields,
            scraped_at=scraped_at,
        )

    def __listing_page(
        self, *, html: str, page_url: str, page_number: int, total_pages: int
    ) -> ListingPage:
        parsed = parse_listing_rows(html=html, page_url=page_url)
        return ListingPage(
            page_number=page_number,
            total_pages=total_pages,
            rows=parsed.rows,
            skipped_rows=parsed.skipped_rows,
        )
