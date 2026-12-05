"""ss.lv ad detail pages to a price, the ad's description and its labelled fields."""

import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict
from selectolax.lexbor import LexborHTMLParser, LexborNode

from src.products.models import RawField
from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.list_parser import cell_text
from src.scrapers.sslv.prices import Price, parse_price

LOCATION_KEY = "location"
LOCATION_LABEL = "Vieta:"
POSTED_AT_KEY = "posted_at"
POSTED_AT_LABEL = "Datums:"
SYSTEM_DIV_ID = "content_sys_div_msg"
TEXT_NODE_TAG = "-text"
LINE_BREAK_TAG = "br"
BLOCK_TAGS_LEFT_OUT = frozenset({"table"})
TAGS_LEFT_OUT = frozenset({"script", "style", "noscript", "iframe", "template"})
WHITESPACE_RUN = re.compile(r"\s+")
BLANK_LINE_RUN = re.compile(r"\n{3,}")


class ParsedDetail(BaseModel):
    model_config = ConfigDict(frozen=True)

    price: Decimal
    currency: str
    description: str
    raw_fields: tuple[RawField, ...]


def parse_detail_page(*, html: str, page_url: str) -> ParsedDetail:
    """Read the attribute rows, description, location, date and price.

    Raise SslvError without a price; a page without a description gives "".
    """
    tree = LexborHTMLParser(html)
    price = read_price(tree=tree)
    if price is None:
        raise SslvError("no price on detail page", url=page_url, retryable=False)
    location = read_location(tree=tree)
    posted_at = read_posted_at(tree=tree)
    raw_fields = [
        *read_options(tree=tree),
        *([location] if location is not None else []),
        *([posted_at] if posted_at is not None else []),
    ]
    return ParsedDetail(
        price=price.amount,
        currency=price.currency,
        description=read_description(tree=tree),
        raw_fields=tuple(raw_fields),
    )


def read_description(*, tree: LexborHTMLParser) -> str:
    """The own text of #msg_div_msg, line breaks kept (sslv_site.md "Detail Page")."""
    message_div = tree.css_first("#msg_div_msg")
    if message_div is None:
        return ""
    lines = "".join(description_pieces(node=message_div)).split("\n")
    joined = "\n".join(WHITESPACE_RUN.sub(" ", line).strip() for line in lines)
    return BLANK_LINE_RUN.sub("\n\n", joined).strip()


def description_pieces(*, node: LexborNode) -> list[str]:
    """Text of the node's children, `<br>` and left-out tables as newlines."""
    pieces: list[str] = []
    for child in node.iter(include_text=True):
        if child.tag == TEXT_NODE_TAG:
            # Raw newlines in the source are layout, not the seller's line breaks.
            pieces.append(WHITESPACE_RUN.sub(" ", child.text_content or ""))
        elif child.tag == LINE_BREAK_TAG or child.tag in BLOCK_TAGS_LEFT_OUT:
            pieces.append("\n")
        elif (
            child.tag is None
            or child.tag.startswith("-")
            or child.tag in TAGS_LEFT_OUT
            or child.attributes.get("id") == SYSTEM_DIV_ID
        ):
            continue
        else:
            pieces.extend(description_pieces(node=child))
    return pieces


# The options and price tables sit inside #msg_div_msg next to the ad text, so their
# cells are selected directly, and read_description leaves the tables out.
def read_price(*, tree: LexborHTMLParser) -> Price | None:
    price_cell = tree.css_first("td.ads_price#tdo_8")
    return (
        parse_price(text=cell_text(node=price_cell)) if price_cell is not None else None
    )


def read_options(*, tree: LexborHTMLParser) -> list[RawField]:
    """Every attribute row of every options table, in page order."""
    fields: list[RawField] = []
    for value_cell in tree.css("table.options_list td.ads_opt[id]"):
        row = value_cell.parent
        label_cell = row.css_first("td.ads_opt_name") if row is not None else None
        if label_cell is None:
            continue
        fields.append(
            RawField(
                key=value_cell.attributes.get("id") or "",
                label=cell_text(node=label_cell),
                value=cell_text(node=value_cell),
            )
        )
    return fields


def read_location(*, tree: LexborHTMLParser) -> RawField | None:
    # Only the Vieta: row is read; the rest of the contacts table is personal data.
    for contact_row in tree.css("table.contacts_table tr"):
        label_cell = contact_row.css_first("td.ads_contacts_name")
        value_cell = contact_row.css_first("td.ads_contacts")
        if (
            label_cell is not None
            and value_cell is not None
            and cell_text(node=label_cell) == LOCATION_LABEL
        ):
            return RawField(
                key=LOCATION_KEY, label=LOCATION_LABEL, value=cell_text(node=value_cell)
            )
    return None


def read_posted_at(*, tree: LexborHTMLParser) -> RawField | None:
    for footer_cell in tree.css("td.msg_footer"):
        footer_text = cell_text(node=footer_cell)
        if footer_text.startswith(POSTED_AT_LABEL):
            return RawField(
                key=POSTED_AT_KEY,
                label=POSTED_AT_LABEL,
                value=footer_text.removeprefix(POSTED_AT_LABEL),
            )
    return None
