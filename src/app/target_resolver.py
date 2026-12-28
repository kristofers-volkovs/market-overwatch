"""Turns the owner's url, search words and filters into a scan target, and reads its filter form."""

from collections.abc import Sequence

from src.app.dto import FilterForm
from src.app.exceptions import FilterFormError, InvalidScrapeTargetError
from src.configs import error_context
from src.products import FilterValue
from src.scrapers import ScraperError
from src.scrapers.protocols import ScanTarget, ScraperProtocol


class TargetResolver:
    def __init__(self, *, scraper: ScraperProtocol) -> None:
        self.__scraper = scraper

    def resolve(
        self,
        *,
        url: str | None,
        search: str | None,
        filters: Sequence[FilterValue],
    ) -> ScanTarget:
        """The target with `filters` set."""
        target = self.__resolve_target(url=url, search=search)
        try:
            return self.__scraper.with_filters(target=target, filters=filters)
        except ScraperError as error:
            raise FilterFormError("the filters could not be applied") from error

    async def read_filter_form(
        self, *, url: str | None, search: str | None
    ) -> FilterForm:
        """The filters the target offers; none for a search."""
        target = self.__resolve_target(url=url, search=search)
        try:
            with error_context(
                "reading the filter form", target_url=target.display_url
            ):
                fields = await self.__scraper.read_filter_fields(target=target)
        except ScraperError as error:
            raise FilterFormError("could not read the filter form") from error
        return FilterForm(target_url=target.display_url, fields=fields)

    def __resolve_target(self, *, url: str | None, search: str | None) -> ScanTarget:
        try:
            return self.__scraper.resolve_target(url=url, search=search)
        except ScraperError as error:
            raise InvalidScrapeTargetError(error.msg) from error
