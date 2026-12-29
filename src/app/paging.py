"""Which items a page of a list shows."""

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class PagePosition:
    # From 1; 1 when there are no items.
    page_number: int
    # 0 when there are no items.
    page_count: int
    # Items before the page.
    offset: int


def page_position(*, item_count: int, page_size: int, page_number: int) -> PagePosition:
    """The page asked for, or the nearest there is."""
    page_count = math.ceil(item_count / page_size)
    shown_page_number = max(1, min(page_number, page_count))
    return PagePosition(
        page_number=shown_page_number,
        page_count=page_count,
        offset=(shown_page_number - 1) * page_size,
    )
