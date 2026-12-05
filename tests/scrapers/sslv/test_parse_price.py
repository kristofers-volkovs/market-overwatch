from decimal import Decimal

import pytest

from src.scrapers.sslv.prices import Price, parse_price


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("290  €", Decimal("290")),
        ("1,725  €", Decimal("1725")),
        ("429,000  €", Decimal("429000")),
        ("46.03 €", Decimal("46.03")),
        ("1.10 €/m²", Decimal("1.10")),
        ("320 €/t.", Decimal("320")),
        ("63,000  € maiņai", Decimal("63000")),
        ("429 000 € (3 698.28 €/m²)", Decimal("429000")),
        ("3 698.28 €", Decimal("3698.28")),
        ("1\u00a0725 €", Decimal("1725")),
    ],
)
def test_returns_first_euro_amount(text: str, amount: Decimal) -> None:
    assert parse_price(text=text) == Price(amount=amount, currency="EUR")


@pytest.mark.parametrize(
    "text",
    [
        "pērku",
        "maiņai",
        "-",
        "",
        "290",
        "12,34 €",
        "1,5 €",
        "1.234,56 €",
        "1,2345 €",
    ],
)
def test_returns_none_without_euro_amount(text: str) -> None:
    assert parse_price(text=text) is None
