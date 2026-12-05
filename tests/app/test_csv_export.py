import csv
import gzip
import io
from datetime import UTC, datetime
from decimal import Decimal

from src.app.csv_export import (
    FIXED_COLUMNS,
    GZIP_THRESHOLD_BYTES,
    build_csv_file,
    products_to_csv,
)
from src.products import RawField, ScrapedProduct

SCRAPED_AT = datetime(2026, 11, 29, 12, 30, 15, tzinfo=UTC)


def make_product(
    *,
    source_id: str = "abcde",
    title: str = "Dell OptiPlex 7050",
    description: str = "Strādā.\nAr lādētāju.",
    price: Decimal = Decimal("150"),
    raw_fields: tuple[RawField, ...] = (),
) -> ScrapedProduct:
    return ScrapedProduct(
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


def field(*, label: str, value: str) -> RawField:
    return RawField(key="", label=label, value=value)


def read_rows(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(content.decode("utf-8"), newline=""))
    rows = list(reader)
    return list(reader.fieldnames or []), rows


class TestProductsToCsv:
    def test_header_has_fixed_columns_then_labels_in_first_seen_order(self) -> None:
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

        assert header == [*FIXED_COLUMNS, "Marka", "Slots", "Vieta"]

    def test_label_with_and_without_colon_is_one_column(self) -> None:
        products = [
            make_product(raw_fields=(field(label="Marka:", value="Dell"),)),
            make_product(raw_fields=(field(label="Marka", value="HP"),)),
        ]

        header, rows = read_rows(products_to_csv(products=products))

        assert header == [*FIXED_COLUMNS, "Marka"]
        assert [row["Marka"] for row in rows] == ["Dell", "HP"]

    def test_missing_label_is_empty_cell(self) -> None:
        products = [
            make_product(raw_fields=(field(label="Marka:", value="Dell"),)),
            make_product(raw_fields=(field(label="Vieta:", value="Rīga"),)),
        ]

        _, rows = read_rows(products_to_csv(products=products))

        assert rows[0]["Vieta"] == ""
        assert rows[1]["Marka"] == ""

    def test_fixed_values(self) -> None:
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

        assert header == [*FIXED_COLUMNS, "Piezīmes"]
        assert rows[0]["Piezīmes"] == "a; b"

    def test_commas_quotes_and_newlines_survive(self) -> None:
        value = '12 "GB",\nnew'
        title = 'Klēpjdators, "jauns"\nar lādētāju'
        product = make_product(
            title=title,
            raw_fields=(field(label="Atmiņas apjoms, Mb:", value=value),),
        )

        header, rows = read_rows(products_to_csv(products=[product]))

        assert header == [*FIXED_COLUMNS, "Atmiņas apjoms, Mb"]
        assert len(rows) == 1
        assert rows[0]["Atmiņas apjoms, Mb"] == value
        assert rows[0]["title"] == title

    def test_description_column_follows_title(self) -> None:
        assert FIXED_COLUMNS[FIXED_COLUMNS.index("title") + 1] == "description"

    def test_multi_line_description_round_trips_through_csv_reader(self) -> None:
        description = 'Pārdodu, jo "jauna" nopirkta.\nOtrā rinda, ar komatu.\n\nBeigas'
        product = make_product(description=description)

        content = products_to_csv(products=[product])
        records = list(csv.reader(io.StringIO(content.decode("utf-8"), newline="")))

        assert len(records) == 2
        [header, record] = records
        assert record[header.index("description")] == description
        assert record[header.index("title")] == product.title
        assert record[header.index("price")] == "150"

    def test_latvian_text_is_utf8(self) -> None:
        product = make_product(raw_fields=(field(label="Stāvoklis:", value="lietota"),))

        content = products_to_csv(products=[product])

        assert not content.startswith(b"\xef\xbb\xbf")
        text = content.decode("utf-8")
        assert "Stāvoklis" in text
        assert "lietota" in text

    def test_no_products_gives_header_only(self) -> None:
        header, rows = read_rows(products_to_csv(products=[]))

        assert header == list(FIXED_COLUMNS)
        assert rows == []


class TestBuildCsvFile:
    def test_small_file_is_plain_csv(self) -> None:
        content = b"source\r\nsslv\r\n"

        csv_file = build_csv_file(content=content, filename_stem="sslv_computers")

        assert csv_file.filename == "sslv_computers.csv"
        assert csv_file.content == content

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
