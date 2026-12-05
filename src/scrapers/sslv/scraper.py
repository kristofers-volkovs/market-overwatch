"""ss.lv implementation of ScraperProtocol: list pages and detail pages via the client."""

import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import datetime
from typing import Protocol
from urllib.parse import urlsplit

from src.products import FilterField, FilterValue
from src.products.models import ListingRow, ScrapedProduct
from src.scrapers.protocols import ListingPage, ScanTarget
from src.scrapers.sslv.detail_parser import parse_detail_page
from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.filter_form import (
    filter_echo_mismatches,
    filter_post_data,
    parse_filter_form,
)
from src.scrapers.sslv.list_parser import (
    SSLV_SOURCE,
    parse_listing_rows,
    parse_total_pages,
)
from src.scrapers.sslv.protocols import SslvClientProtocol
from src.scrapers.sslv.urls import (
    category_path_from_detail_url,
    filter_page_url,
    list_page_url,
    resolve_target,
)

logger = logging.getLogger(__name__)


class FetchPage(Protocol):
    async def __call__(self, *, url: str) -> str: ...


def require_filterable(*, target: ScanTarget) -> None:
    if target.query:
        raise SslvError(
            "a search cannot be filtered", url=target.display_url, retryable=False
        )


def require_filter_echo(*, html: str, page_url: str, sent: dict[str, str]) -> None:
    """Raise SslvError unless the page's form echoes every sent filter value."""
    echoed = parse_filter_form(html=html, page_url=page_url).echoed
    mismatches = filter_echo_mismatches(sent=sent, echoed=echoed)
    if mismatches:
        raise SslvError(
            f"filter did not apply: {', '.join(mismatches)}",
            url=page_url,
            retryable=False,
        )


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

    def with_filters(
        self, *, target: ScanTarget, filters: list[FilterValue]
    ) -> ScanTarget:
        if not filters:
            return target
        require_filterable(target=target)
        return target.model_copy(update={"filters": tuple(filters)})

    def list_pages(
        self, *, target: ScanTarget, max_pages: int
    ) -> AsyncGenerator[ListingPage]:
        """Yield pages 1 to min(max_pages, total); page 1's HTML also gives the total.

        A later page that redirects, or a later search page with no rows, ends the list;
        on a filtered list such a redirect fails the scan, as the filter may be lost.
        A target with filters is listed in its own cookie session, every page's echo checked.
        """
        if target.filters:
            return self.__filtered_pages(target=target, max_pages=max_pages)
        return self.__plain_pages(target=target, max_pages=max_pages)

    async def __plain_pages(
        self, *, target: ScanTarget, max_pages: int
    ) -> AsyncGenerator[ListingPage]:
        first_html = await self.__client.fetch(
            url=list_page_url(target=target, page_number=1)
        )
        pages = self.__pages(
            target=target,
            max_pages=max_pages,
            first_html=first_html,
            fetch=self.__client.fetch,
            sent=None,
        )
        async with aclosing(pages):
            async for page in pages:
                yield page

    async def __filtered_pages(
        self, *, target: ScanTarget, max_pages: int
    ) -> AsyncGenerator[ListingPage]:
        """The filter steps of sslv_site.md "Category Filters"; any doubt fails the scan."""
        require_filterable(target=target)
        list_url = list_page_url(target=target, page_number=1)
        list_html = await self.__client.fetch(url=list_url)
        form = parse_filter_form(html=list_html, page_url=list_url)
        sent = filter_post_data(form=form, filters=target.filters, page_url=list_url)
        filter_url = filter_page_url(target=target, page_number=1)
        # The session block spans the generator, so closing it drops the cookies.
        async with self.__client.session() as session:
            await session.expect_redirect(url=filter_url)
            location = await session.expect_redirect(url=filter_url, form=sent)
            if urlsplit(location).path != urlsplit(filter_url).path:
                raise SslvError(
                    "filter was not stored", url=filter_url, retryable=False
                )
            try:
                first_html = await session.fetch(url=filter_url)
            except SslvError as exc:
                if not exc.redirected:
                    raise
                raise SslvError(
                    "filter was not stored", url=filter_url, retryable=False
                ) from exc
            pages = self.__pages(
                target=target,
                max_pages=max_pages,
                first_html=first_html,
                fetch=session.fetch,
                sent=sent,
            )
            async with aclosing(pages):
                async for page in pages:
                    yield page

    async def __pages(
        self,
        *,
        target: ScanTarget,
        max_pages: int,
        first_html: str,
        fetch: FetchPage,
        sent: dict[str, str] | None,
    ) -> AsyncGenerator[ListingPage]:
        """Pages from page 1's HTML on; `sent` is the filter POST each page must echo."""
        total_pages = parse_total_pages(html=first_html)
        for page_number in range(1, min(max_pages, total_pages) + 1):
            page_url = (
                list_page_url(target=target, page_number=page_number)
                if sent is None
                else filter_page_url(target=target, page_number=page_number)
            )
            if page_number == 1:
                html = first_html
            else:
                try:
                    html = await fetch(url=page_url)
                except SslvError as exc:
                    if not exc.redirected:
                        raise
                    if sent is not None:
                        # A lost filter session answers the same way (sslv_site.md "Category Filters").
                        raise SslvError(
                            "filter was lost or the list shrank",
                            url=page_url,
                            retryable=False,
                        ) from exc
                    # The list shrank since page 1 (sslv_site.md "Pagination").
                    log_early_end(
                        page_url=page_url,
                        reason="redirected",
                        pages_read=page_number - 1,
                        total_pages=total_pages,
                    )
                    return
            if sent is not None:
                require_filter_echo(html=html, page_url=page_url, sent=sent)
            page = self.__listing_page(
                html=html,
                page_url=page_url,
                page_number=page_number,
                total_pages=total_pages,
            )
            if (
                page_number > 1
                and target.query
                and not page.rows
                and not page.skipped_rows
            ):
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
