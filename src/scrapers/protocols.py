"""Provider-owned Protocol every scraper implements, and the models it exchanges."""

from collections.abc import AsyncGenerator, Sequence
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from src.products import FilterField, FilterValue, ListingRow, Product, ScrapedProduct


class ScanTarget(BaseModel):
    """A resolved category, search or both to scan; search is empty without search words."""

    model_config = ConfigDict(frozen=True)

    source: str
    category_path: str
    display_url: str
    search: str = ""
    filters: tuple[FilterValue, ...] = ()
    # Read only by the scraper that made it.
    payload: dict[str, str]


class ListingPage(BaseModel):
    """One fetched listing page; skipped_rows maps reason to count."""

    model_config = ConfigDict(frozen=True)

    page_number: int
    total_pages: int
    rows: tuple[ListingRow, ...]
    skipped_rows: dict[str, int]


class ScraperProtocol(Protocol):
    source: str

    def resolve_target(self, *, url: str | None, search: str | None) -> ScanTarget: ...

    async def read_filter_fields(
        self, *, target: ScanTarget
    ) -> tuple[FilterField, ...]:
        """The filters the target's source offers; empty when it cannot be filtered."""
        ...

    def with_filters(
        self, *, target: ScanTarget, filters: Sequence[FilterValue]
    ) -> ScanTarget:
        """The target with `filters` set; unchanged when there are none."""
        ...

    def list_pages(
        self, *, target: ScanTarget, max_pages: int
    ) -> AsyncGenerator[ListingPage]:
        """An async generator: iterate it with `async for`, called without `await`; has `aclose()`."""
        ...

    async def fetch_product(
        self, *, row: ListingRow, scraped_at: datetime
    ) -> ScrapedProduct: ...

    def to_product(self, *, scraped: ScrapedProduct) -> Product:
        """The typed product for the product's own category; never raises on a value."""
        ...

    def product_class(self, *, category_path: str) -> type[Product]:
        """The class to_product gives for products of this category path; GenericProduct when unmapped."""
        ...
