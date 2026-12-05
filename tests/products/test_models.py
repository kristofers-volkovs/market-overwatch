from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.products import ListingRow, RawField, ScrapedProduct


def test_raw_field_trims_surrounding_whitespace() -> None:
    field = RawField(key="tdo_127", label="  Marka: ", value="\n Asus  RTX \t")

    assert field.label == "Marka:"
    assert field.value == "Asus  RTX"


def test_raw_field_allows_empty_key() -> None:
    field = RawField(key="", label="Vieta:", value="Rīga")

    assert field.key == ""


def test_models_are_frozen() -> None:
    row = ListingRow(
        source="sslv",
        source_id="abcde",
        url="https://www.ss.lv/msg/lv/electronics/abcde.html",
        title="Asus RTX 4070",
        price=Decimal("450.00"),
        currency="EUR",
        row_fields=(),
    )

    with pytest.raises(ValidationError):
        row.title = "Something else"  # type: ignore[misc]  # assignment must be rejected at runtime


def test_scraped_product_rejects_naive_scraped_at() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        ScrapedProduct(
            source="sslv",
            source_id="abcde",
            url="https://www.ss.lv/msg/lv/electronics/abcde.html",
            category_path="electronics",
            title="Asus RTX 4070",
            description="",
            price=Decimal("450.00"),
            currency="EUR",
            raw_fields=(),
            scraped_at=datetime(2026, 11, 29, 12, 0),
        )


def test_scraped_product_description_trims_ends_keeps_line_breaks() -> None:
    product = ScrapedProduct(
        source="sslv",
        source_id="abcde",
        url="https://www.ss.lv/msg/lv/electronics/abcde.html",
        category_path="electronics",
        title="Asus RTX 4070",
        description="\n  Pirmā rinda\n\nOtrā rinda \n",
        price=Decimal("450.00"),
        currency="EUR",
        raw_fields=(),
        scraped_at=datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
    )

    assert product.description == "Pirmā rinda\n\nOtrā rinda"
