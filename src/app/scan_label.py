"""What a scan is of, kept in its row, and the name a message gives it."""

from pydantic import BaseModel, ConfigDict

from src.app.dto import DescribedTarget
from src.app.scraper_registry import ScraperRegistry
from src.app.target_text import filter_lines
from src.products import GenericProduct, Product
from src.scrapers.protocols import ScanTarget


class ScanLabel(BaseModel):
    """Stored with every scan: a `/scrape` has no target row that would say it."""

    model_config = ConfigDict(frozen=True)

    source: str
    category_path: str
    target_url: str
    search: str
    # One "Label: display" line per filter.
    filter_lines: tuple[str, ...]


def scan_label(*, target: ScanTarget) -> ScanLabel:
    return ScanLabel(
        source=target.source,
        category_path=target.category_path,
        target_url=target.display_url,
        search=target.search,
        filter_lines=filter_lines(target=target),
    )


def category_name(*, product_class: type[Product], category_path: str) -> str:
    """`Video card` from the class, else `Computers / pc` from `electronics/computers/pc`."""
    if product_class is not GenericProduct:
        return product_class.product_type.replace("_", " ").capitalize()
    # The last part alone may say little: a district, or `all`.
    top_category, _, parts_below = category_path.partition("/")
    name = parts_below or top_category
    return name.replace("/", " / ").replace("-", " ").capitalize()


def describe_label(
    *, label: ScanLabel, scraper_registry: ScraperRegistry
) -> DescribedTarget:
    """Named by the product class its category has now, which is stored nowhere."""
    product_class = scraper_registry.product_class(
        source=label.source, category_path=label.category_path
    )
    return DescribedTarget(
        category_name=category_name(
            product_class=product_class, category_path=label.category_path
        ),
        category_path=label.category_path,
        target_url=label.target_url,
        search=label.search,
        filter_lines=label.filter_lines,
    )
