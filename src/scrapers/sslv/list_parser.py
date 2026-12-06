"""ss.lv category list and search result pages to listing rows."""

import re
from collections import Counter

from pydantic import BaseModel, ConfigDict
from selectolax.lexbor import LexborHTMLParser, LexborNode

from src.products import ListingRow, RawField
from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.origin import SSLV_ORIGIN
from src.scrapers.sslv.prices import parse_price

SSLV_SOURCE = "sslv"
SKIP_NOT_AN_AD = "not_an_ad"
SKIP_NO_PRICE = "no_price"
SKIP_COLUMN_MISMATCH = "column_mismatch"

PRICE_HEADER = "Cena"
AD_ROW_ID = re.compile(r"tr_(\d+)")
PAGE_NUMBER = re.compile(r"page(\d+)\.html")


class ParsedListing(BaseModel):
    """The ad rows of one list page and how many rows were skipped, by reason."""

    model_config = ConfigDict(frozen=True)

    rows: tuple[ListingRow, ...]
    skipped_rows: dict[str, int]


def parse_listing_rows(*, html: str, page_url: str) -> ParsedListing:
    """Read every ad row of a list page; raise SslvError when the page has no list."""
    tree = LexborHTMLParser(html)
    head_line = tree.css_first("tr#head_line")
    if head_line is None:
        raise SslvError("no listing table", url=page_url, retryable=False)
    # The first header cell is the ad text column, not a data column.
    labels = [cell_text(node=cell) for cell in head_line.css("td")[1:]]
    rows: list[ListingRow] = []
    skipped_rows: Counter[str] = Counter()
    for row_node in tree.css("tr[id^=tr_]"):
        row_or_skip_reason = parse_row(row_node=row_node, labels=labels)
        if isinstance(row_or_skip_reason, str):
            skipped_rows[row_or_skip_reason] += 1
        else:
            rows.append(row_or_skip_reason)
    return ParsedListing(rows=tuple(rows), skipped_rows=dict(skipped_rows))


def parse_row(*, row_node: LexborNode, labels: list[str]) -> ListingRow | str:
    """A listing row, or the skip reason when the row cannot be one."""
    # tr[id^=tr_] also matches banner rows such as tr_bnr_712 (sslv_site.md "List and Search Rows").
    id_match = AD_ROW_ID.fullmatch(row_node.attributes.get("id") or "")
    title_link = row_node.css_first("a.am")
    if id_match is None or title_link is None:
        return SKIP_NOT_AN_AD
    data_cells = row_node.css("td.msga2-o, td.msga2-r")
    if len(data_cells) != len(labels):
        return SKIP_COLUMN_MISMATCH
    row_fields = tuple(
        RawField(key="", label=label, value=cell_text(node=cell))
        for label, cell in zip(labels, data_cells, strict=True)
    )
    price_texts = [field.value for field in row_fields if field.label == PRICE_HEADER]
    price = parse_price(text=price_texts[0]) if price_texts else None
    if price is None:
        return SKIP_NO_PRICE
    return ListingRow(
        source=SSLV_SOURCE,
        source_id=id_match.group(1),
        url=SSLV_ORIGIN + (title_link.attributes.get("href") or ""),
        # Titles hold inner newlines (sslv_site.md "List and Search Rows").
        title=" ".join(cell_text(node=title_link).split()),
        price=price.amount,
        currency=price.currency,
        row_fields=row_fields,
    )


def parse_total_pages(*, html: str) -> int:
    """Total page count of a list; 1 when the page has no previous-page link."""
    # On page 1 the previous link wraps to the last page (sslv_site.md "Pagination").
    previous_link = LexborHTMLParser(html).css_first("a.navi[rel=prev]")
    if previous_link is None:
        return 1
    page_match = PAGE_NUMBER.search(previous_link.attributes.get("href") or "")
    return int(page_match.group(1)) if page_match else 1


def cell_text(*, node: LexborNode) -> str:
    return node.text(separator=" ", strip=True)
