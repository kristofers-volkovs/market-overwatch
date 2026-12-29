import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession

from scenarios.harness.scan_workers import scan_workers, wait_for_scans_to_end
from src.app import (
    CsvFile,
    FilterFormError,
    InvalidScrapeTargetError,
    ScanPool,
    ScrapeService,
    ScrapeStats,
)
from src.db import Scan, ScanRepository, StoredError, StoredProduct
from src.products import FilterValue, ListingRow, Product, ScrapedProduct
from src.scrapers import ScraperError
from src.scrapers.protocols import ListingPage
from tests.app.conftest import (
    REQUEST_DELAY_SECONDS,
    SITE_WIDE_SEARCH_TARGET,
    ServePages,
    WaitForNotification,
    generic_product,
    make_page,
    product_from_row,
    read_csv,
    table_rows,
)
from tests.conftest import TARGET

URL = "https://www.ss.lv/lv/electronics/computers/video/"
CHANNEL_ID = 4242
PRICE_MAXIMUM = FilterValue(key="price", label="Cena", maximum="300", display="max 300")


def finished_call(notifier_mock: AsyncMock) -> tuple[ScrapeStats, CsvFile | None]:
    notifier_mock.scrape_finished.assert_awaited_once()
    arguments = notifier_mock.scrape_finished.await_args.kwargs
    assert arguments["channel_id"] == CHANNEL_ID
    stats: ScrapeStats = arguments["stats"]
    csv_file: CsvFile | None = arguments["csv_file"]
    return stats, csv_file


def block_fetches(scraper_mock: MagicMock) -> tuple[asyncio.Event, asyncio.Event]:
    """Make every detail fetch wait; the events: one has started, and let them go on."""
    fetch_started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_fetch(*, row: ListingRow, scraped_at: datetime) -> ScrapedProduct:
        fetch_started.set()
        await release.wait()
        return await product_from_row(row=row, scraped_at=scraped_at)

    scraper_mock.fetch_product.side_effect = blocked_fetch
    return fetch_started, release


async def fetch_failing_on_b(
    *, row: ListingRow, scraped_at: datetime
) -> ScrapedProduct:
    if row.source_id == "b":
        raise ScraperError("HTTP 404")
    return await product_from_row(row=row, scraped_at=scraped_at)


async def scan_and_errors(*, session: AsyncSession) -> tuple[str, list[str]]:
    """The status of the only scan and the messages of its errors, sorted."""
    [scan] = await table_rows(session=session, table=Scan.__table__)
    errors = await table_rows(session=session, table=StoredError.__table__)
    assert {error["scan_id"] for error in errors} == {scan["id"]}
    return scan["status"], sorted(error["message"] for error in errors)


def csv_source_ids(csv_file: CsvFile) -> list[str]:
    _, rows = read_csv(csv_file.content)
    return [row["source_id"] for row in rows]


def error_log_text(*, caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.ERROR
    )


def start_log_line(*, caplog: pytest.LogCaptureFixture) -> str:
    [line] = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Scan started:")
    ]
    return line


def return_not_a_product(**_: object) -> object:
    """A scraper breaking its contract, so the service's own CSV building fails."""
    return object()


class TestStartScrape:
    async def test_returns_started_with_capped_pages_and_estimate(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        wait_for_notification: WaitForNotification,
    ) -> None:
        started = await scrape_service.start_scrape(
            url=URL, search=None, pages=50, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        assert started.target_url == TARGET.display_url
        assert started.pages == 20
        assert started.estimated_seconds == 20 * 31 * REQUEST_DELAY_SECONDS
        assert started.filter_lines == ()
        scraper_mock.resolve_target.assert_called_once_with(url=URL, search=None)
        scraper_mock.list_pages.assert_called_once_with(target=TARGET, max_pages=20)

    async def test_invalid_url_raises_before_any_fetch(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.resolve_target.side_effect = ScraperError(
            "search URLs are not supported"
        )

        with pytest.raises(InvalidScrapeTargetError) as raised:
            await scrape_service.start_scrape(
                url=URL, search=None, pages=3, channel_id=CHANNEL_ID
            )

        assert raised.value.msg == "search URLs are not supported"
        assert isinstance(raised.value.__cause__, ScraperError)
        scraper_mock.list_pages.assert_not_called()

    async def test_fetches_every_row_and_notifies(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a", "b"]),
                make_page(page_number=2, source_ids=["c", "d"]),
            ]
        )

        await scrape_service.start_scrape(
            url=URL, search=None, pages=2, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert stats == ScrapeStats(
            target_url=TARGET.display_url,
            pages_read=2,
            rows_seen=4,
            products_fetched=4,
            skipped_rows={},
            errors=(),
            elapsed_seconds=0,
            partial=False,
        )
        assert csv_file is not None
        assert csv_file.filename == "sslv-video-20261129-123015.csv"
        assert csv_source_ids(csv_file) == ["a", "b", "c", "d"]

    async def test_reads_every_list_page_first_and_skips_a_repeated_row(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        wait_for_notification: WaitForNotification,
    ) -> None:
        events: list[str] = []
        # A new ad pushed "b" from page 1 onto page 2 during the scrape.
        pages = [
            make_page(page_number=1, source_ids=["a", "b"]),
            make_page(page_number=2, source_ids=["b", "c"]),
        ]

        async def listing(**_: object) -> AsyncIterator[ListingPage]:
            for page in pages:
                events.append(f"page {page.page_number}")
                yield page

        async def record_fetch(
            *, row: ListingRow, scraped_at: datetime
        ) -> ScrapedProduct:
            events.append(row.source_id)
            return await product_from_row(row=row, scraped_at=scraped_at)

        scraper_mock.list_pages.side_effect = listing
        scraper_mock.fetch_product.side_effect = record_fetch

        await scrape_service.start_scrape(
            url=URL, search=None, pages=2, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        assert events == ["page 1", "page 2", "a", "b", "c"]
        _, csv_file = finished_call(notifier_mock)
        assert csv_file is not None
        assert csv_source_ids(csv_file) == ["a", "b", "c"]

    async def test_failed_detail_page_is_counted_and_scrape_continues(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a", "b"]),
                make_page(page_number=2, source_ids=["c", "d"]),
            ]
        )

        scraper_mock.fetch_product.side_effect = fetch_failing_on_b

        await scrape_service.start_scrape(
            url=URL, search=None, pages=2, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert stats.products_fetched == 3
        assert stats.rows_seen == 4
        assert stats.errors == ("ScraperError: HTTP 404",)
        assert stats.partial is False
        assert csv_file is not None
        assert csv_source_ids(csv_file) == ["a", "c", "d"]

    async def test_product_that_cannot_be_mapped_is_an_error_line(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a", "b", "c"])])

        def fail_on_b(*, scraped: ScrapedProduct) -> Product:
            if scraped.source_id == "b":
                raise ValueError("cannot map b")
            return generic_product(scraped=scraped)

        scraper_mock.to_product.side_effect = fail_on_b

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert stats.errors == ("ValueError: cannot map b",)
        assert stats.products_fetched == 2
        assert stats.partial is False
        assert csv_file is not None
        assert csv_source_ids(csv_file) == ["a", "c"]
        notifier_mock.scrape_failed.assert_not_awaited()

    async def test_failed_list_page_returns_partial(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(
            pages=[make_page(page_number=1, source_ids=["a", "b"])],
            error=ScraperError("HTTP 503"),
        )

        await scrape_service.start_scrape(
            url=URL, search=None, pages=5, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert stats.partial is True
        assert stats.pages_read == 1
        assert stats.errors == ("ScraperError: HTTP 503",)
        assert csv_file is not None
        assert csv_source_ids(csv_file) == ["a", "b"]
        notifier_mock.scrape_failed.assert_not_awaited()

    async def test_first_list_page_failure_gives_no_file(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(pages=[], error=ScraperError("HTTP 404"))

        await scrape_service.start_scrape(
            url=URL, search=None, pages=5, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert csv_file is None
        assert stats.partial is True
        assert stats.pages_read == 0
        assert stats.errors == ("ScraperError: HTTP 404",)

    async def test_unexpected_detail_error_is_recorded_and_scrape_continues(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a", "b", "c"])])

        async def odd_page_on_b(
            *, row: ListingRow, scraped_at: datetime
        ) -> ScrapedProduct:
            if row.source_id == "b":
                raise ValueError("1 validation error\nprice\n  must be positive")
            return await product_from_row(row=row, scraped_at=scraped_at)

        scraper_mock.fetch_product.side_effect = odd_page_on_b

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert stats.errors == (
            "ValueError: 1 validation error price must be positive",
        )
        assert stats.products_fetched == 2
        assert stats.partial is False
        assert csv_file is not None
        assert csv_source_ids(csv_file) == ["a", "c"]
        notifier_mock.scrape_failed.assert_not_awaited()
        assert "must be positive" in error_log_text(caplog=caplog)

    async def test_zero_products_gives_no_file(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=[], skipped_rows={"no_price": 2})
            ]
        )

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        stats, csv_file = finished_call(notifier_mock)
        assert csv_file is None
        assert stats.products_fetched == 0
        assert stats.rows_seen == 2
        assert stats.partial is False

    async def test_a_second_scrape_runs_beside_the_first(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        fetch_started, release = block_fetches(scraper_mock)

        first = await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await asyncio.wait_for(fetch_started.wait(), timeout=1)
        second = await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID + 1
        )

        assert (first.scans_ahead, first.other_scans_running) == (0, 0)
        assert (second.scans_ahead, second.other_scans_running) == (0, 1)
        release.set()
        await wait_for_scans_to_end()
        assert sorted(
            call.kwargs["channel_id"]
            for call in notifier_mock.scrape_finished.await_args_list
        ) == [CHANNEL_ID, CHANNEL_ID + 1]

    async def test_leaves_a_manual_scan_row_and_its_errors(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a", "b"])])

        scraper_mock.fetch_product.side_effect = fetch_failing_on_b

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_scans_to_end()

        [scan] = await table_rows(session=session, table=Scan.__table__)
        assert (scan["target_id"], scan["kind"]) == (None, "manual")
        assert scan["status"] == "finished"
        assert scan["stats"]["details_fetched"] == 1
        [error] = await table_rows(session=session, table=StoredError.__table__)
        assert (error["scan_id"], error["message"]) == (scan["id"], "HTTP 404")
        assert await table_rows(session=session, table=StoredProduct.__table__) == []

    async def test_filter_form_is_read_while_a_scrape_runs(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        fetch_started, release = block_fetches(scraper_mock)
        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await asyncio.wait_for(fetch_started.wait(), timeout=1)

        form = await scrape_service.read_filter_form(url=URL, search=None)

        assert form.target_url == TARGET.display_url
        scraper_mock.read_filter_fields.assert_awaited_once_with(target=TARGET)
        release.set()
        await wait_for_notification()

    async def test_unexpected_error_notifies_failure(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        scraper_mock.to_product.side_effect = return_not_a_product

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        notifier_mock.scrape_failed.assert_awaited_once_with(channel_id=CHANNEL_ID)
        notifier_mock.scrape_finished.assert_not_awaited()

    async def test_failed_post_is_retried_without_the_csv(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a", "b"])])
        post_attempts: list[dict[str, object]] = []

        async def reject_first_post(**arguments: object) -> None:
            post_attempts.append(arguments)
            if len(post_attempts) == 1:
                raise RuntimeError("upload rejected")

        notifier_mock.scrape_finished.side_effect = reject_first_post

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_scans_to_end()

        first_post, retry = post_attempts
        lost_csv_file = first_post["csv_file"]
        assert isinstance(lost_csv_file, CsvFile)
        assert first_post.get("csv_attach_failed", False) is False
        assert retry == {
            "channel_id": CHANNEL_ID,
            "stats": first_post["stats"],
            "csv_file": None,
            "csv_attach_failed": True,
        }
        notifier_mock.scrape_failed.assert_not_awaited()
        error_text = error_log_text(caplog=caplog)
        assert "upload rejected" in error_text
        assert "products_fetched=2" in error_text
        assert lost_csv_file.filename in error_text
        assert await scan_and_errors(session=session) == (
            "finished",
            ["upload rejected"],
        )

    async def test_failed_post_without_csv_is_not_retried(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        caplog: pytest.LogCaptureFixture,
        session: AsyncSession,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=[])])
        notifier_mock.scrape_finished.side_effect = RuntimeError("channel gone")

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_scans_to_end()

        notifier_mock.scrape_finished.assert_awaited_once()
        assert notifier_mock.scrape_finished.await_args.kwargs["csv_file"] is None
        notifier_mock.scrape_failed.assert_not_awaited()
        assert "channel gone" in error_log_text(caplog=caplog)
        assert await scan_and_errors(session=session) == ("finished", ["channel gone"])

    async def test_failed_retry_is_logged_and_does_not_escape(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        caplog: pytest.LogCaptureFixture,
        session: AsyncSession,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        notifier_mock.scrape_finished.side_effect = [
            RuntimeError("upload rejected"),
            RuntimeError("channel gone"),
        ]

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_scans_to_end()

        assert notifier_mock.scrape_finished.await_count == 2
        notifier_mock.scrape_failed.assert_not_awaited()
        error_text = error_log_text(caplog=caplog)
        assert "upload rejected" in error_text
        assert "channel gone" in error_text
        assert await scan_and_errors(session=session) == (
            "finished",
            ["channel gone", "upload rejected"],
        )

    async def test_failure_notification_error_does_not_escape(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        caplog: pytest.LogCaptureFixture,
        session: AsyncSession,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        scraper_mock.to_product.side_effect = return_not_a_product
        notifier_mock.scrape_failed.side_effect = RuntimeError("discord down")

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_scans_to_end()

        notifier_mock.scrape_failed.assert_awaited_once_with(channel_id=CHANNEL_ID)
        notifier_mock.scrape_finished.assert_not_awaited()
        assert "discord down" in error_log_text(caplog=caplog)
        status, saved = await scan_and_errors(session=session)
        assert status == "failed"
        # Beside the error of the scrape itself.
        assert len(saved) == 2
        assert "discord down" in saved

    async def test_closing_the_pool_cancels_the_running_scrape(
        self,
        scrape_service: ScrapeService,
        scan_pool: ScanPool,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a", "b"])])
        fetch_started = asyncio.Event()

        async def never_finishing_fetch(**_: object) -> ScrapedProduct:
            fetch_started.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        scraper_mock.fetch_product.side_effect = never_finishing_fetch

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await asyncio.wait_for(fetch_started.wait(), timeout=1)
        await scan_pool.close()
        await asyncio.sleep(0)

        assert scraper_mock.fetch_product.await_count == 1
        notifier_mock.scrape_finished.assert_not_awaited()
        notifier_mock.scrape_failed.assert_not_awaited()

    async def test_start_line_names_no_search_and_no_filters_for_a_plain_scan(
        self,
        scrape_service: ScrapeService,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        serve_pages(pages=[])
        caplog.set_level(logging.INFO)

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        assert start_log_line(caplog=caplog).endswith(
            f" target_id=None kind=manual page_limit=1 target={TARGET.display_url}"
            " search=none filters=none"
        )

    async def test_start_line_names_the_filters(
        self,
        scrape_service: ScrapeService,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        serve_pages(pages=[])
        caplog.set_level(logging.INFO)
        condition = FilterValue(
            key="condition", label="Stāv.", value="used", display="lietota"
        )

        await scrape_service.start_scrape(
            url=URL,
            search=None,
            pages=1,
            channel_id=CHANNEL_ID,
            filters=[PRICE_MAXIMUM, condition],
        )
        await wait_for_notification()

        assert start_log_line(caplog=caplog).endswith(
            " search=none filters=[Cena: max 300; Stāv.: lietota]"
        )

    async def test_start_line_names_the_search_words(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        serve_pages(pages=[])
        scraper_mock.resolve_target.return_value = SITE_WIDE_SEARCH_TARGET
        caplog.set_level(logging.INFO)

        await scrape_service.start_scrape(
            url=None, search="rtx 3060", pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        assert start_log_line(caplog=caplog).endswith(" search='rtx 3060' filters=none")

    async def test_filters_reach_the_listing_and_the_stats(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])

        started = await scrape_service.start_scrape(
            url=URL,
            search=None,
            pages=1,
            channel_id=CHANNEL_ID,
            filters=[PRICE_MAXIMUM],
        )
        await wait_for_notification()

        scraper_mock.with_filters.assert_called_once_with(
            target=TARGET, filters=[PRICE_MAXIMUM]
        )
        filtered_target = TARGET.model_copy(update={"filters": (PRICE_MAXIMUM,)})
        scraper_mock.list_pages.assert_called_once_with(
            target=filtered_target, max_pages=1
        )
        assert started.filter_lines == ("Cena: max 300",)
        assert started.search == ""
        stats, _ = finished_call(notifier_mock)
        assert stats.filter_lines == ("Cena: max 300",)
        assert stats.search == ""

    async def test_search_reaches_the_target_and_the_stats(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        wait_for_notification: WaitForNotification,
    ) -> None:
        scraper_mock.resolve_target.return_value = SITE_WIDE_SEARCH_TARGET

        started = await scrape_service.start_scrape(
            url=None, search="rtx 3060", pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        scraper_mock.resolve_target.assert_called_once_with(url=None, search="rtx 3060")
        scraper_mock.list_pages.assert_called_once_with(
            target=SITE_WIDE_SEARCH_TARGET, max_pages=1
        )
        assert started.search == SITE_WIDE_SEARCH_TARGET.search
        assert started.target_url == SITE_WIDE_SEARCH_TARGET.display_url
        stats, _ = finished_call(notifier_mock)
        assert stats.search == SITE_WIDE_SEARCH_TARGET.search
        assert stats.filter_lines == ()

    async def test_scraper_refusing_the_filters_raises_filter_form_error_and_starts_nothing(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        cause = ScraperError("a search cannot be filtered")
        scraper_mock.with_filters.side_effect = cause

        with pytest.raises(FilterFormError) as raised:
            await scrape_service.start_scrape(
                url=URL,
                search=None,
                pages=1,
                channel_id=CHANNEL_ID,
                filters=[PRICE_MAXIMUM],
            )

        assert raised.value.__cause__ is cause
        scraper_mock.list_pages.assert_not_called()
        assert scan_workers() == []

    async def test_site_wide_search_csv_is_named_search(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        scraper_mock.resolve_target.return_value = SITE_WIDE_SEARCH_TARGET
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])

        await scrape_service.start_scrape(
            url=None, search="rtx 3060", pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_notification()

        _, csv_file = finished_call(notifier_mock)
        assert csv_file is not None
        assert csv_file.filename == "sslv-search-20261129-123015.csv"

    async def test_an_error_of_the_database_is_not_posted_in_the_channel(
        self,
        scrape_service: ScrapeService,
        notifier_mock: AsyncMock,
        serve_pages: ServePages,
        session: AsyncSession,
        mocker: MockerFixture,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        mocker.patch.object(
            ScanRepository, "write_progress", side_effect=OSError("table scans")
        )

        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        await wait_for_scans_to_end()

        stats, csv_file = finished_call(notifier_mock)
        assert stats.errors == ()
        assert csv_file is not None
        status, saved = await scan_and_errors(session=session)
        assert status == "finished"
        assert set(saved) == {"table scans"}
