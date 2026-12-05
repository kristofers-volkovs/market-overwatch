"""ss.lv price text to an amount and currency."""

import re
from decimal import Decimal
from typing import NamedTuple

EURO_CURRENCY = "EUR"
THOUSANDS_SEPARATORS = ", \u00a0"
# See sslv_site.md "Prices": comma, space or no-break space thousands, dot decimals.
# Never start inside a number, so malformed text such as `1.234,56 €` gives none.
EURO_AMOUNT = re.compile(
    r"(?<![\d.,])(?<!\d[ \u00a0])(\d{1,3}(?:["
    + THOUSANDS_SEPARATORS
    + r"]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*€"
)


class Price(NamedTuple):
    amount: Decimal
    currency: str


def parse_price(*, text: str) -> Price | None:
    """The first number followed by `€`, or None when there is none."""
    match = EURO_AMOUNT.search(text)
    if match is None:
        return None
    digits = match.group(1)
    for separator in THOUSANDS_SEPARATORS:
        digits = digits.replace(separator, "")
    return Price(amount=Decimal(digits), currency=EURO_CURRENCY)
