"""Products as CSV bytes, the attachment built from them, and its filename stem."""

import csv
import gzip
import io
from collections.abc import Sequence
from datetime import datetime

from src.app.dto import CsvFile
from src.products import GenericProduct, Product

COMMON_COLUMNS = (
    "source",
    "source_id",
    "url",
    "category_path",
    "title",
    "description",
    "price",
    "currency",
    "scraped_at",
    "posted_at",
    "location",
)
GZIP_THRESHOLD_BYTES = 8 * 1024 * 1024
DUPLICATE_VALUE_SEPARATOR = "; "
NO_CATEGORY_CSV_NAME = "search"


def column_name(label: str) -> str:
    return label.removesuffix(":")


def csv_cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def label_columns(*, products: Sequence[Product]) -> tuple[str, ...]:
    """One column per raw field label, in first-seen order."""
    columns: dict[str, None] = {}
    for product in products:
        for raw_field in product.raw_fields:
            columns.setdefault(column_name(raw_field.label), None)
    return tuple(columns)


def typed_columns(*, products: Sequence[Product]) -> tuple[str, ...]:
    """The typed fields every class present has, in the first product's class order."""
    product_classes = {type(product) for product in products}
    return tuple(
        name
        for name in type(products[0]).typed_field_names()
        if all(name in product_class.model_fields for product_class in product_classes)
    )


def label_values(*, product: Product, columns: Sequence[str]) -> list[str]:
    values_by_column: dict[str, list[str]] = {}
    for raw_field in product.raw_fields:
        values_by_column.setdefault(column_name(raw_field.label), []).append(
            raw_field.value
        )
    return [
        DUPLICATE_VALUE_SEPARATOR.join(values_by_column.get(column, []))
        for column in columns
    ]


def field_values(*, product: Product, columns: Sequence[str]) -> list[str]:
    return [csv_cell_text(getattr(product, column)) for column in columns]


def products_to_csv(*, products: Sequence[Product]) -> bytes:
    """UTF-8 CSV: common columns, then raw labels when all are generic, else the shared typed fields."""
    if all(isinstance(product, GenericProduct) for product in products):
        extra_columns = label_columns(products=products)
        extra_values = label_values
    else:
        extra_columns = typed_columns(products=products)
        extra_values = field_values

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow([*COMMON_COLUMNS, *extra_columns])
    for product in products:
        writer.writerow(
            [
                *field_values(product=product, columns=COMMON_COLUMNS),
                *extra_values(product=product, columns=extra_columns),
            ]
        )
    return buffer.getvalue().encode("utf-8")


def build_products_csv(
    *,
    products: Sequence[Product],
    source: str,
    category_path: str,
    csv_kind: str | None,
    now: datetime,
) -> CsvFile | None:
    """The products as a named attachment; None without products."""
    if not products:
        return None
    return build_csv_file(
        content=products_to_csv(products=products),
        filename_stem=csv_filename_stem(
            source=source, category_path=category_path, csv_kind=csv_kind, now=now
        ),
    )


def build_csv_file(*, content: bytes, filename_stem: str) -> CsvFile:
    """Plain `.csv` up to the threshold, `.csv.gz` above it."""
    if len(content) > GZIP_THRESHOLD_BYTES:
        return CsvFile(
            filename=f"{filename_stem}.csv.gz", content=gzip.compress(content)
        )
    return CsvFile(filename=f"{filename_stem}.csv", content=content)


def csv_filename_stem(
    *, source: str, category_path: str, csv_kind: str | None, now: datetime
) -> str:
    """`source-category[-csv_kind]-YYYYmmdd-HHMMSS`; `search` stands in for no category."""
    category_name = category_path.rsplit("/", maxsplit=1)[-1] or NO_CATEGORY_CSV_NAME
    kind_part = f"{csv_kind}-" if csv_kind else ""
    return f"{source}-{category_name}-{kind_part}{now:%Y%m%d-%H%M%S}"
