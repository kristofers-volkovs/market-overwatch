"""Stored rows back to what the scraper takes and gives: a `ScanTarget` and a `ScrapedProduct`."""

from src.db import OverwatchTarget, Snapshot, StoredProduct
from src.products import FilterValue, RawField, ScrapedProduct
from src.scrapers.protocols import ScanTarget


def scan_target_from_stored(*, target: OverwatchTarget) -> ScanTarget:
    """The stored target as the scraper takes it; filters are not checked here."""
    return ScanTarget(
        source=target.source,
        category_path=target.category_path,
        display_url=target.display_url,
        search=target.search,
        filters=tuple(
            FilterValue.model_validate(filter_value) for filter_value in target.filters
        ),
        payload=dict(target.payload),
    )


def scraped_from_stored(
    *, product: StoredProduct, snapshot: Snapshot
) -> ScrapedProduct:
    """The product as scraped when its snapshot was written."""
    return ScrapedProduct(
        source=product.source,
        source_id=product.source_id,
        url=product.url,
        category_path=product.category_path,
        title=snapshot.title,
        description=snapshot.description,
        price=snapshot.price,
        currency=snapshot.currency,
        raw_fields=tuple(
            RawField.model_validate(raw_field) for raw_field in snapshot.raw_fields
        ),
        scraped_at=snapshot.created_at,
    )
