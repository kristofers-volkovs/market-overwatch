"""Scraped products as CSV bytes, and the attachment built from them."""

import csv
import gzip
import io
from collections.abc import Sequence

from src.app.dto import CsvFile
from src.products import ScrapedProduct

FIXED_COLUMNS = (
    "source",
    "source_id",
    "url",
    "category_path",
    "title",
    "description",
    "price",
    "currency",
    "scraped_at",
)
GZIP_THRESHOLD_BYTES = 8 * 1024 * 1024
DUPLICATE_VALUE_SEPARATOR = "; "


def column_name(label: str) -> str:
    return label.removesuffix(":")


def products_to_csv(*, products: Sequence[ScrapedProduct]) -> bytes:
    """UTF-8 CSV: fixed columns, then one column per raw field label in first-seen order."""
    label_columns: dict[str, None] = {}
    for product in products:
        for raw_field in product.raw_fields:
            label_columns.setdefault(column_name(raw_field.label), None)

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow([*FIXED_COLUMNS, *label_columns])
    for product in products:
        values_by_column: dict[str, list[str]] = {}
        for raw_field in product.raw_fields:
            values_by_column.setdefault(column_name(raw_field.label), []).append(
                raw_field.value
            )
        fixed_values = [
            product.source,
            product.source_id,
            product.url,
            product.category_path,
            product.title,
            product.description,
            str(product.price),
            product.currency,
            product.scraped_at.isoformat(),
        ]
        label_values = [
            DUPLICATE_VALUE_SEPARATOR.join(values_by_column.get(column, []))
            for column in label_columns
        ]
        writer.writerow([*fixed_values, *label_values])
    return buffer.getvalue().encode("utf-8")


def build_csv_file(*, content: bytes, filename_stem: str) -> CsvFile:
    """Plain `.csv` up to the threshold, `.csv.gz` above it."""
    if len(content) > GZIP_THRESHOLD_BYTES:
        return CsvFile(
            filename=f"{filename_stem}.csv.gz", content=gzip.compress(content)
        )
    return CsvFile(filename=f"{filename_stem}.csv", content=content)
