"""Scrapers by source, to type each scraped product through the scraper that made it."""

from collections.abc import Sequence

from src.app.exceptions import UnknownSourceError
from src.products import Product, ScrapedProduct
from src.scrapers.protocols import ScraperProtocol


class ScraperRegistry:
    def __init__(self, *, scrapers: Sequence[ScraperProtocol]) -> None:
        self.__scrapers = {scraper.source: scraper for scraper in scrapers}

    def to_product(self, *, scraped: ScrapedProduct) -> Product:
        scraper = self.__scrapers.get(scraped.source)
        if scraper is None:
            raise UnknownSourceError(f"no scraper for source {scraped.source!r}")
        return scraper.to_product(scraped=scraped)
