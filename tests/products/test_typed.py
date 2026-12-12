from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from src.products import Flat, GenericProduct, VideoCard


def common_fields() -> dict[str, Any]:
    return {
        "source": "sslv",
        "source_id": "abcde",
        "url": "https://www.ss.lv/msg/lv/electronics/abcde.html",
        "category_path": "electronics",
        "title": "Asus RTX 4070",
        "description": "",
        "price": Decimal("450.00"),
        "currency": "EUR",
        "scraped_at": datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
        "raw_fields": (),
    }


def test_typed_field_names() -> None:
    assert GenericProduct.typed_field_names() == ()
    assert VideoCard.typed_field_names() == (
        "brand",
        "model",
        "memory_mb",
        "slot",
        "condition",
    )
    assert Flat.typed_field_names() == (
        "city",
        "district",
        "street",
        "rooms",
        "area_m2",
        "floor",
        "total_floors",
        "series",
        "house_type",
        "price_per_m2",
    )


def test_class_names() -> None:
    assert (GenericProduct.product_type, GenericProduct.product_category) == (
        "generic",
        "other",
    )
    assert (VideoCard.product_type, VideoCard.product_category) == (
        "video_card",
        "electronics",
    )
    assert (Flat.product_type, Flat.product_category) == ("flat", "real_estate")


def test_every_typed_field_is_optional() -> None:
    video_card = VideoCard(**common_fields())
    flat = Flat(**common_fields())

    assert all(
        getattr(video_card, name) is None for name in VideoCard.typed_field_names()
    )
    assert all(getattr(flat, name) is None for name in Flat.typed_field_names())


def test_products_are_frozen() -> None:
    video_card = VideoCard(**common_fields(), brand="Asus")

    with pytest.raises(ValidationError):
        video_card.brand = "MSI"  # type: ignore[misc]  # assignment must be rejected at runtime


def test_rejects_naive_posted_at() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        GenericProduct(**common_fields(), posted_at=datetime(2026, 11, 29, 12, 0))
