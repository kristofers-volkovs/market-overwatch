from unittest.mock import MagicMock

from src.app import FilterForm, ScrapeService
from src.products import FilterField, FilterKind
from tests.app.conftest import TARGET

URL = "https://www.ss.lv/lv/electronics/computers/video/"
FIELDS = [FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT)]


class TestDescribeFilters:
    async def test_delegates_to_the_target_resolver(
        self, scrape_service: ScrapeService, scraper_mock: MagicMock
    ) -> None:
        scraper_mock.describe_filters.return_value = FIELDS

        form = await scrape_service.describe_filters(url=URL, search="rtx 3060")

        assert form == FilterForm(target_url=TARGET.display_url, fields=tuple(FIELDS))
        scraper_mock.resolve_target.assert_called_once_with(url=URL, search="rtx 3060")
        scraper_mock.describe_filters.assert_awaited_once_with(target=TARGET)
