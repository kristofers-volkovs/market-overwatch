"""Whether a list row shows a change against a product's latest snapshot."""

from collections.abc import Sequence
from decimal import Decimal

from src.products import ListingRow, RawField


def row_changed(
    *,
    row: ListingRow,
    snapshot_price: Decimal,
    snapshot_currency: str,
    snapshot_row_fields: Sequence[RawField],
) -> bool:
    """Price or currency differs; or, with the same label set, any value differs.

    Rows of another shape (other labels) change only by price. Title and key are never compared.
    """
    if row.price != snapshot_price or row.currency != snapshot_currency:
        return True
    row_labels = {field.label for field in row.row_fields}
    snapshot_labels = {field.label for field in snapshot_row_fields}
    if row_labels != snapshot_labels:
        return False
    row_pairs = sorted((field.label, field.value) for field in row.row_fields)
    snapshot_pairs = sorted((field.label, field.value) for field in snapshot_row_fields)
    return row_pairs != snapshot_pairs
