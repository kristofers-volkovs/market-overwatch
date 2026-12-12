from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from src.app import ScraperRegistry, UnknownSourceError
from src.products import GenericProduct, ScrapedProduct, VideoCard
from src.scrapers.protocols import ScraperProtocol

SCRAPED_AT = datetime(2026, 11, 29, 12, 30, 15, tzinfo=UTC)


def make_scraped(*, source: str) -> ScrapedProduct:
    return ScrapedProduct(
        source=source,
        source_id="abcde",
        url="https://example.com/abcde.html",
        category_path="electronics/computers",
        title="Dell OptiPlex 7050",
        description="Strādā.",
        price=Decimal("150"),
        currency="EUR",
        raw_fields=(),
        scraped_at=SCRAPED_AT,
    )


def make_scraper(*, mocker: MockerFixture, source: str) -> MagicMock:
    mock: MagicMock = mocker.MagicMock(spec=ScraperProtocol)
    mock.source = source
    return mock


class TestScraperRegistry:
    def test_calls_the_scraper_whose_source_matches(
        self, mocker: MockerFixture
    ) -> None:
        sslv_scraper = make_scraper(mocker=mocker, source="sslv")
        other_scraper = make_scraper(mocker=mocker, source="other")
        scraped = make_scraped(source="other")
        product = GenericProduct.model_validate(scraped.model_dump())
        other_scraper.to_product.return_value = product
        registry = ScraperRegistry(scrapers=[sslv_scraper, other_scraper])

        result = registry.to_product(scraped=scraped)

        assert result is product
        other_scraper.to_product.assert_called_once_with(scraped=scraped)
        sslv_scraper.to_product.assert_not_called()

    def test_unknown_source_raises(self, mocker: MockerFixture) -> None:
        registry = ScraperRegistry(
            scrapers=[make_scraper(mocker=mocker, source="sslv")]
        )

        with pytest.raises(UnknownSourceError):
            registry.to_product(scraped=make_scraped(source="nowhere"))

    def test_product_class_asks_the_scraper_whose_source_matches(
        self, mocker: MockerFixture
    ) -> None:
        sslv_scraper = make_scraper(mocker=mocker, source="sslv")
        other_scraper = make_scraper(mocker=mocker, source="other")
        other_scraper.product_class.return_value = VideoCard
        registry = ScraperRegistry(scrapers=[sslv_scraper, other_scraper])

        result = registry.product_class(
            source="other", category_path="electronics/computers/completing-pc/video"
        )

        assert result is VideoCard
        other_scraper.product_class.assert_called_once_with(
            category_path="electronics/computers/completing-pc/video"
        )
        sslv_scraper.product_class.assert_not_called()

    def test_product_class_of_an_unknown_source_raises(
        self, mocker: MockerFixture
    ) -> None:
        registry = ScraperRegistry(
            scrapers=[make_scraper(mocker=mocker, source="sslv")]
        )

        with pytest.raises(UnknownSourceError):
            registry.product_class(source="nowhere", category_path="")
