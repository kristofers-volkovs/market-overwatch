from collections.abc import Sequence
from decimal import Decimal

from src.app.row_change import row_changed
from src.products import ListingRow, RawField


def build_row(
    *,
    row_fields: Sequence[RawField],
    price: Decimal = Decimal("250"),
    currency: str = "EUR",
    title: str = "RTX 3060, strādā",
) -> ListingRow:
    return ListingRow(
        source="sslv",
        source_id="abc123",
        url="https://www.ss.lv/msg/lv/electronics/abc123.html",
        title=title,
        price=price,
        currency=currency,
        row_fields=tuple(row_fields),
    )


MODEL = RawField(key="", label="Modelis:", value="RTX 3060")
MEMORY = RawField(key="", label="Atmiņa:", value="12 GB")


class TestRowChanged:
    def test_same_labels_values_and_price_is_unchanged(self) -> None:
        row = build_row(row_fields=[MODEL, MEMORY])

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL, MEMORY],
        )

    def test_a_value_differs_is_changed(self) -> None:
        row = build_row(row_fields=[MODEL, MEMORY.model_copy(update={"value": "8 GB"})])

        assert row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL, MEMORY],
        )

    def test_price_differs_is_changed(self) -> None:
        row = build_row(row_fields=[MODEL], price=Decimal("240"))

        assert row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL],
        )

    def test_currency_differs_is_changed(self) -> None:
        row = build_row(row_fields=[MODEL], currency="USD")

        assert row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL],
        )

    def test_other_label_set_with_the_same_price_is_unchanged(self) -> None:
        row = build_row(
            row_fields=[MODEL, RawField(key="", label="Pagasts:", value="x")]
        )

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL, MEMORY],
        )

    def test_other_label_set_with_another_price_is_changed(self) -> None:
        row = build_row(
            row_fields=[MODEL, RawField(key="", label="Pagasts:", value="x")],
            price=Decimal("200"),
        )

        assert row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL, MEMORY],
        )

    def test_title_alone_differs_is_unchanged(self) -> None:
        row = build_row(row_fields=[MODEL], title="Pavisam cits teksts")

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL],
        )

    def test_key_alone_differs_is_unchanged(self) -> None:
        row = build_row(row_fields=[MODEL.model_copy(update={"key": "tdo_8"})])

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL],
        )

    def test_whole_number_price_equals_the_same_price_with_decimals(self) -> None:
        row = build_row(row_fields=[MODEL], price=Decimal("100"))

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("100.00"),
            snapshot_currency="EUR",
            snapshot_row_fields=[MODEL],
        )

    def test_a_repeated_label_in_another_order_is_unchanged(self) -> None:
        first = RawField(key="", label="Modelis:", value="RTX 3060")
        second = RawField(key="", label="Modelis:", value="Gigabyte")
        row = build_row(row_fields=[first, second])

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[second, first],
        )

    def test_a_repeated_label_with_one_value_changed_is_changed(self) -> None:
        first = RawField(key="", label="Modelis:", value="RTX 3060")
        second = RawField(key="", label="Modelis:", value="Gigabyte")
        row = build_row(row_fields=[first, second.model_copy(update={"value": "MSI"})])

        assert row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[second, first],
        )

    def test_no_row_fields_on_either_side_is_unchanged(self) -> None:
        row = build_row(row_fields=[])

        assert not row_changed(
            row=row,
            snapshot_price=Decimal("250"),
            snapshot_currency="EUR",
            snapshot_row_fields=[],
        )
