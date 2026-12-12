from unittest.mock import MagicMock

import pytest

from src.app import FilterForm, FilterFormError, InvalidScrapeTargetError
from src.app.target_resolver import TargetResolver
from src.products import FilterChoice, FilterField, FilterKind, FilterValue
from src.scrapers import ScraperError
from tests.app.conftest import TARGET

URL = "https://www.ss.lv/lv/electronics/computers/video/"
FIELDS = [
    FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT),
    FilterField(
        key="condition",
        label="Stāv.",
        kind=FilterKind.CHOICE,
        choices=(FilterChoice(value="6752", label="lietota"),),
    ),
]
PRICE_MAXIMUM = FilterValue(key="price", label="Cena", maximum="300", display="max 300")


class TestResolve:
    def test_returns_the_target_with_the_filters_set(
        self, target_resolver: TargetResolver, scraper_mock: MagicMock
    ) -> None:
        target = target_resolver.resolve(url=URL, search=None, filters=[PRICE_MAXIMUM])

        assert target == TARGET.model_copy(update={"filters": (PRICE_MAXIMUM,)})
        scraper_mock.resolve_target.assert_called_once_with(url=URL, search=None)
        scraper_mock.with_filters.assert_called_once_with(
            target=TARGET, filters=[PRICE_MAXIMUM]
        )

    def test_without_filters_returns_the_resolved_target(
        self, target_resolver: TargetResolver
    ) -> None:
        assert target_resolver.resolve(url=URL, search=None) == TARGET

    def test_refused_target_raises_invalid_scrape_target(
        self, target_resolver: TargetResolver, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.resolve_target.side_effect = ScraperError(
            "search URLs are not supported"
        )

        with pytest.raises(InvalidScrapeTargetError) as raised:
            target_resolver.resolve(url=URL, search=None)

        assert raised.value.msg == "search URLs are not supported"
        assert isinstance(raised.value.__cause__, ScraperError)
        scraper_mock.with_filters.assert_not_called()

    def test_refused_filters_raise_filter_form_error(
        self, target_resolver: TargetResolver, scraper_mock: MagicMock
    ) -> None:
        cause = ScraperError("a search cannot be filtered")
        scraper_mock.with_filters.side_effect = cause

        with pytest.raises(FilterFormError) as raised:
            target_resolver.resolve(url=URL, search=None, filters=[PRICE_MAXIMUM])

        assert raised.value.msg == "the filters could not be applied"
        assert raised.value.__cause__ is cause


class TestDescribeFilters:
    async def test_returns_the_fields_of_the_resolved_target(
        self, target_resolver: TargetResolver, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.describe_filters.return_value = FIELDS

        form = await target_resolver.describe_filters(url=URL, search="rtx 3060")

        assert form == FilterForm(target_url=TARGET.display_url, fields=tuple(FIELDS))
        scraper_mock.resolve_target.assert_called_once_with(url=URL, search="rtx 3060")
        scraper_mock.describe_filters.assert_awaited_once_with(target=TARGET)

    async def test_refused_target_raises_invalid_scrape_target(
        self, target_resolver: TargetResolver, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.resolve_target.side_effect = ScraperError(
            "search URLs are not supported"
        )

        with pytest.raises(InvalidScrapeTargetError) as raised:
            await target_resolver.describe_filters(url=URL, search=None)

        assert raised.value.msg == "search URLs are not supported"
        assert isinstance(raised.value.__cause__, ScraperError)
        scraper_mock.describe_filters.assert_not_awaited()

    async def test_scraper_failure_raises_filter_form_error(
        self, target_resolver: TargetResolver, scraper_mock: MagicMock
    ) -> None:
        cause = ScraperError("no filter form")
        scraper_mock.describe_filters.side_effect = cause

        with pytest.raises(FilterFormError) as raised:
            await target_resolver.describe_filters(url=URL, search=None)

        assert raised.value.msg == "could not read the filter form"
        assert raised.value.__cause__ is cause
        assert any("reading the filter form" in note for note in cause.__notes__)
