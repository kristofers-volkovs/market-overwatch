import csv
import gzip
import io
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

from src.app.csv_export import (
    COMMON_COLUMNS,
    GZIP_THRESHOLD_BYTES,
    build_csv_file,
    products_to_csv,
)
from src.products import Flat, GenericProduct, Product, RawField, VideoCard

SCRAPED_AT = datetime(2026, 11, 29, 12, 30, 15, tzinfo=UTC)


def make_product(
    *,
    source_id: str = "abcde",
    title: str = "Dell OptiPlex 7050",
    description: str = "Strādā.\nAr lādētāju.",
    price: Decimal = Decimal("150"),
    raw_fields: tuple[RawField, ...] = (),
) -> GenericProduct:
    return GenericProduct(
        source="sslv",
        source_id=source_id,
        url=f"https://www.ss.lv/msg/lv/electronics/computers/{source_id}.html",
        category_path="electronics/computers",
        title=title,
        description=description,
        price=price,
        currency="EUR",
        raw_fields=raw_fields,
        scraped_at=SCRAPED_AT,
    )


def make_video_card(
    *,
    source_id: str = "card",
    brand: str | None = "Gigabyte",
    model: str | None = "RTX 3060",
    memory_mb: int | None = 8192,
) -> VideoCard:
    return VideoCard(
        **make_product(
            source_id=source_id,
            raw_fields=(field(label="Marka:", value="Gigabyte"),),
        ).model_dump(),
        brand=brand,
        model=model,
        memory_mb=memory_mb,
        slot="PCI-E",
        condition="lietota",
    )


def make_flat(*, source_id: str = "flat") -> Flat:
    return Flat(
        **make_product(source_id=source_id, price=Decimal("74000")).model_dump(),
        city="Rīga",
        rooms=1,
        area_m2=Decimal("18.2"),
        price_per_m2=Decimal("4065.93"),
    )


def field(*, label: str, value: str) -> RawField:
    return RawField(key="", label=label, value=value)


def read_rows(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(content.decode("utf-8"), newline=""))
    rows = list(reader)
    return list(reader.fieldnames or []), rows


class TestProductsToCsv:
    def test_header_has_common_columns_then_labels_in_first_seen_order(self) -> None:
        products = [
            make_product(
                source_id="first",
                raw_fields=(
                    field(label="Marka:", value="Dell"),
                    field(label="Slots:", value="4"),
                ),
            ),
            make_product(
                source_id="second",
                raw_fields=(
                    field(label="Slots:", value="2"),
                    field(label="Vieta:", value="Rīga"),
                ),
            ),
        ]

        header, _ = read_rows(products_to_csv(products=products))

        assert header == [*COMMON_COLUMNS, "Marka", "Slots", "Vieta"]

    def test_label_with_and_without_colon_is_one_column(self) -> None:
        products = [
            make_product(raw_fields=(field(label="Marka:", value="Dell"),)),
            make_product(raw_fields=(field(label="Marka", value="HP"),)),
        ]

        header, rows = read_rows(products_to_csv(products=products))

        assert header == [*COMMON_COLUMNS, "Marka"]
        assert [row["Marka"] for row in rows] == ["Dell", "HP"]

    def test_missing_label_is_empty_cell(self) -> None:
        products = [
            make_product(raw_fields=(field(label="Marka:", value="Dell"),)),
            make_product(raw_fields=(field(label="Vieta:", value="Rīga"),)),
        ]

        _, rows = read_rows(products_to_csv(products=products))

        assert rows[0]["Vieta"] == ""
        assert rows[1]["Marka"] == ""

    def test_common_values(self) -> None:
        product = make_product(price=Decimal("290.50"))

        _, rows = read_rows(products_to_csv(products=[product]))

        row = rows[0]
        assert row["source"] == "sslv"
        assert row["source_id"] == product.source_id
        assert row["url"] == product.url
        assert row["category_path"] == "electronics/computers"
        assert row["title"] == product.title
        assert row["description"] == product.description
        assert row["price"] == "290.50"
        assert row["currency"] == "EUR"
        assert datetime.fromisoformat(row["scraped_at"]) == SCRAPED_AT

    def test_duplicate_label_values_are_joined(self) -> None:
        product = make_product(
            raw_fields=(
                field(label="Piezīmes:", value="a"),
                field(label="Piezīmes:", value="b"),
            )
        )

        header, rows = read_rows(products_to_csv(products=[product]))

        assert header == [*COMMON_COLUMNS, "Piezīmes"]
        assert rows[0]["Piezīmes"] == "a; b"

    def test_commas_quotes_and_newlines_survive(self) -> None:
        value = '12 "GB",\nnew'
        title = 'Klēpjdators, "jauns"\nar lādētāju'
        product = make_product(
            title=title,
            raw_fields=(field(label="Atmiņas apjoms, Mb:", value=value),),
        )

        header, rows = read_rows(products_to_csv(products=[product]))

        assert header == [*COMMON_COLUMNS, "Atmiņas apjoms, Mb"]
        assert len(rows) == 1
        assert rows[0]["Atmiņas apjoms, Mb"] == value
        assert rows[0]["title"] == title

    def test_description_column_follows_title(self) -> None:
        assert COMMON_COLUMNS[COMMON_COLUMNS.index("title") + 1] == "description"

    def test_no_products_gives_header_only(self) -> None:
        header, rows = read_rows(products_to_csv(products=[]))

        assert header == list(COMMON_COLUMNS)
        assert rows == []

    def test_common_columns_are_the_product_fields(self) -> None:
        assert list(COMMON_COLUMNS) == [
            name for name in Product.model_fields if name != "raw_fields"
        ]

    def test_one_typed_class_gives_its_typed_columns(self) -> None:
        products = [make_video_card(source_id="a"), make_video_card(source_id="b")]

        header, rows = read_rows(products_to_csv(products=products))

        assert header == [
            *COMMON_COLUMNS,
            "brand",
            "model",
            "memory_mb",
            "slot",
            "condition",
        ]
        assert [row["memory_mb"] for row in rows] == ["8192", "8192"]
        assert "Marka" not in header

    def test_flat_decimals_are_plain_numbers(self) -> None:
        _, rows = read_rows(products_to_csv(products=[make_flat()]))

        assert rows[0]["area_m2"] == "18.2"
        assert rows[0]["price_per_m2"] == "4065.93"

    def test_mix_of_classes_gives_common_columns_only(self) -> None:
        video_and_flat = [make_video_card(), make_flat()]
        video_and_generic = [
            make_video_card(source_id="card"),
            make_product(
                source_id="other", raw_fields=(field(label="Šķirne:", value="Taksis"),)
            ),
        ]

        header, rows = read_rows(products_to_csv(products=video_and_flat))
        assert header == list(COMMON_COLUMNS)
        assert len(rows) == 2

        header, rows = read_rows(products_to_csv(products=video_and_generic))
        assert header == list(COMMON_COLUMNS)
        assert [row["source_id"] for row in rows] == ["card", "other"]

    def test_posted_at_and_location_cells(self) -> None:
        posted_at = datetime(2026, 12, 10, 9, 15, tzinfo=timezone(timedelta(hours=2)))
        posted = make_product(source_id="posted").model_copy(
            update={"posted_at": posted_at, "location": "Rīga, Centrs"}
        )
        unknown = make_product(source_id="unknown")

        _, rows = read_rows(products_to_csv(products=[posted, unknown]))

        assert datetime.fromisoformat(rows[0]["posted_at"]) == posted_at
        assert rows[0]["location"] == "Rīga, Centrs"
        assert rows[1]["posted_at"] == ""
        assert rows[1]["location"] == ""

    def test_typed_text_survives_and_none_is_empty(self) -> None:
        model = 'Rtx "5060", ti\nOC'
        products = [
            make_video_card(source_id="a", model=model),
            make_video_card(source_id="b", brand=None, memory_mb=None),
        ]

        _, rows = read_rows(products_to_csv(products=products))

        assert len(rows) == 2
        assert rows[0]["model"] == model
        assert rows[1]["brand"] == ""
        assert rows[1]["memory_mb"] == ""


class TestBuildCsvFile:
    def test_file_at_threshold_stays_plain(self) -> None:
        content = b"a" * GZIP_THRESHOLD_BYTES

        csv_file = build_csv_file(content=content, filename_stem="sslv_computers")

        assert csv_file.filename == "sslv_computers.csv"
        assert csv_file.content == content

    def test_file_over_threshold_is_gzipped(self) -> None:
        content = b"a" * (GZIP_THRESHOLD_BYTES + 1)

        csv_file = build_csv_file(content=content, filename_stem="sslv_computers")

        assert csv_file.filename == "sslv_computers.csv.gz"
        assert gzip.decompress(csv_file.content) == content
