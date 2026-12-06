import asyncio
from unittest.mock import MagicMock

import pytest

from src.app import (
    FilterForm,
    FilterFormError,
    InvalidScrapeTargetError,
    ScrapeAlreadyRunningError,
    ScrapeService,
)
from src.products import FilterChoice, FilterField, FilterKind, ScrapedProduct
from src.scrapers import ScraperError
from tests.app.conftest import (
    SITE_WIDE_SEARCH_TARGET,
    TARGET,
    ServePages,
    WaitForNotification,
    make_page,
)

URL = "https://www.ss.lv/lv/electronics/computers/video/"
CHANNEL_ID = 4242
FIELDS = [
    FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT),
    FilterField(
        key="condition",
        label="Stāv.",
        kind=FilterKind.CHOICE,
        choices=(FilterChoice(value="6752", label="lietota"),),
    ),
]


class TestDescribeFilters:
    async def test_returns_the_fields_of_the_resolved_target(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.describe_filters.return_value = FIELDS

        form = await scrape_service.describe_filters(url=URL, search=None)

        assert form == FilterForm(target_url=TARGET.display_url, fields=tuple(FIELDS))
        scraper_mock.resolve_target.assert_called_once_with(url=URL, search=None)
        scraper_mock.describe_filters.assert_awaited_once_with(target=TARGET)

    async def test_search_gives_no_fields(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.resolve_target.return_value = SITE_WIDE_SEARCH_TARGET

        form = await scrape_service.describe_filters(url=None, search="rtx 3060")

        assert form == FilterForm(
            target_url=SITE_WIDE_SEARCH_TARGET.display_url, fields=()
        )
        scraper_mock.resolve_target.assert_called_once_with(url=None, search="rtx 3060")
        scraper_mock.describe_filters.assert_awaited_once_with(
            target=SITE_WIDE_SEARCH_TARGET
        )

    async def test_refused_while_a_scrape_runs_without_touching_the_scraper(
        self,
        scrape_service: ScrapeService,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        wait_for_notification: WaitForNotification,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a"])])
        release = asyncio.Event()

        async def blocked_fetch(**_: object) -> ScrapedProduct:
            await release.wait()
            raise ScraperError("HTTP 404")

        scraper_mock.fetch_product.side_effect = blocked_fetch
        await scrape_service.start_scrape(
            url=URL, search=None, pages=1, channel_id=CHANNEL_ID
        )
        scraper_mock.resolve_target.reset_mock()

        with pytest.raises(ScrapeAlreadyRunningError):
            await scrape_service.describe_filters(url=URL, search=None)

        scraper_mock.resolve_target.assert_not_called()
        scraper_mock.describe_filters.assert_not_awaited()
        release.set()
        await wait_for_notification()

    async def test_invalid_url_raises_invalid_scrape_url(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.resolve_target.side_effect = ScraperError(
            "search URLs are not supported"
        )

        with pytest.raises(InvalidScrapeTargetError) as raised:
            await scrape_service.describe_filters(url=URL, search=None)

        assert raised.value.msg == "search URLs are not supported"
        assert isinstance(raised.value.__cause__, ScraperError)
        scraper_mock.describe_filters.assert_not_awaited()

    async def test_scraper_failure_raises_filter_form_error(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        cause = ScraperError("no filter form")
        scraper_mock.describe_filters.side_effect = cause

        with pytest.raises(FilterFormError) as raised:
            await scrape_service.describe_filters(url=URL, search=None)

        assert raised.value.msg == "could not read the filter form"
        assert raised.value.__cause__ is cause
        assert any("reading the filter form" in note for note in cause.__notes__)
