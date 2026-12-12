"""Typed products: common ad fields plus the fields a product type adds; no source format."""

from decimal import Decimal
from typing import ClassVar

from pydantic import AwareDatetime, BaseModel, ConfigDict

from src.products.models import RawField


class Product(BaseModel):
    """Fields every ad carries; subclasses add their own typed fields, all optional."""

    model_config = ConfigDict(frozen=True)

    product_type: ClassVar[str]
    product_category: ClassVar[str]

    source: str
    source_id: str
    url: str
    category_path: str
    title: str
    description: str
    price: Decimal
    currency: str
    scraped_at: AwareDatetime
    posted_at: AwareDatetime | None = None
    location: str | None = None
    raw_fields: tuple[RawField, ...]

    @classmethod
    def typed_field_names(cls) -> tuple[str, ...]:
        """The fields the class adds to Product, in declaration order."""
        return tuple(
            name for name in cls.model_fields if name not in Product.model_fields
        )


class GenericProduct(Product):
    """Fallback for an ad no typed class covers."""

    product_type: ClassVar[str] = "generic"
    product_category: ClassVar[str] = "other"


class VideoCard(Product):
    product_type: ClassVar[str] = "video_card"
    product_category: ClassVar[str] = "electronics"

    brand: str | None = None
    model: str | None = None
    memory_mb: int | None = None
    slot: str | None = None
    condition: str | None = None


class Flat(Product):
    product_type: ClassVar[str] = "flat"
    product_category: ClassVar[str] = "real_estate"

    city: str | None = None
    district: str | None = None
    street: str | None = None
    rooms: int | None = None
    area_m2: Decimal | None = None
    floor: int | None = None
    total_floors: int | None = None
    series: str | None = None
    house_type: str | None = None
    price_per_m2: Decimal | None = None
