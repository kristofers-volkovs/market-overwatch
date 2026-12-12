import logging
from unittest.mock import MagicMock

import pytest

from src.app import SKIP_DUPLICATE
from src.app.listing import ListingResult, read_listing
from src.scrapers import ScraperError
from tests.app.conftest import ServePages, make_page, make_row
from tests.conftest import TARGET


class TestReadListing:
    async def test_reads_every_page_up_to_the_limit(
        self, scraper_mock: MagicMock, serve_pages: ServePages
    ) -> None:
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a", "b"]),
                make_page(page_number=2, source_ids=["c"]),
            ]
        )

        listing = await read_listing(scraper=scraper_mock, target=TARGET, page_limit=5)

        assert listing == ListingResult(
            rows=(
                make_row(source_id="a"),
                make_row(source_id="b"),
                make_row(source_id="c"),
            ),
            pages_read=2,
            rows_seen=3,
            skipped_rows={},
            error=None,
        )
        scraper_mock.list_pages.assert_called_once_with(target=TARGET, max_pages=5)

    async def test_skipped_rows_are_summed_per_reason(
        self, scraper_mock: MagicMock, serve_pages: ServePages
    ) -> None:
        serve_pages(
            pages=[
                make_page(
                    page_number=1, source_ids=["a"], skipped_rows={"no_price": 1}
                ),
                make_page(
                    page_number=2,
                    source_ids=["b"],
                    skipped_rows={"no_price": 2, "not_an_ad": 1},
                ),
            ]
        )

        listing = await read_listing(scraper=scraper_mock, target=TARGET, page_limit=2)

        assert listing.skipped_rows == {"no_price": 3, "not_an_ad": 1}
        assert listing.rows_seen == 2 + 4
        assert len(listing.rows) == 2

    async def test_a_row_repeated_on_a_later_page_is_counted_as_duplicate(
        self, scraper_mock: MagicMock, serve_pages: ServePages
    ) -> None:
        # A new ad pushed "b" from page 1 onto page 2 during the read.
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a", "b"]),
                make_page(page_number=2, source_ids=["b", "c"]),
            ]
        )

        listing = await read_listing(scraper=scraper_mock, target=TARGET, page_limit=2)

        assert [row.source_id for row in listing.rows] == ["a", "b", "c"]
        assert listing.skipped_rows == {SKIP_DUPLICATE: 1}
        assert listing.rows_seen == 4

    @pytest.mark.parametrize(
        ("error", "recorded"),
        [
            (ScraperError("HTTP 503"), "ScraperError: HTTP 503"),
            (RuntimeError("parser\n  broke"), "RuntimeError: parser broke"),
        ],
    )
    async def test_an_error_after_page_one_keeps_its_rows(
        self,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        caplog: pytest.LogCaptureFixture,
        error: Exception,
        recorded: str,
    ) -> None:
        serve_pages(
            pages=[make_page(page_number=1, source_ids=["a", "b"])], error=error
        )

        listing = await read_listing(scraper=scraper_mock, target=TARGET, page_limit=5)

        assert listing.pages_read == 1
        assert [row.source_id for row in listing.rows] == ["a", "b"]
        assert listing.error == recorded
        assert any(
            record.levelno == logging.ERROR
            and record.getMessage().startswith(f"{type(error).__name__}: ")
            for record in caplog.records
        )

    async def test_an_error_on_page_one_reads_nothing(
        self, scraper_mock: MagicMock, serve_pages: ServePages
    ) -> None:
        serve_pages(pages=[], error=ScraperError("HTTP 404"))

        listing = await read_listing(scraper=scraper_mock, target=TARGET, page_limit=5)

        assert listing == ListingResult(
            rows=(),
            pages_read=0,
            rows_seen=0,
            skipped_rows={},
            error="ScraperError: HTTP 404",
        )
