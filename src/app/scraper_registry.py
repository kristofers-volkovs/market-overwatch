"""Scrapers by source, to type each scraped product through the scraper that made it."""

from collections.abc import Sequence

from src.app.exceptions import UnknownSourceError
from src.products import Product, ScrapedProduct
from src.scrapers.protocols import ScraperProtocol


class ScraperRegistry:
    def __init__(self, *, scrapers: Sequence[ScraperProtocol]) -> None:
        self.__scrapers = {scraper.source: scraper for scraper in scrapers}

    def to_product(self, *, scraped: ScrapedProduct) -> Product:
        return self.__scraper_for(source=scraped.source).to_product(scraped=scraped)

    def product_class(self, *, source: str, category_path: str) -> type[Product]:
        return self.__scraper_for(source=source).product_class(
            category_path=category_path
        )

    def __scraper_for(self, *, source: str) -> ScraperProtocol:
        scraper = self.__scrapers.get(source)
        if scraper is None:
            raise UnknownSourceError(f"no scraper for source {source!r}")
        return scraper
