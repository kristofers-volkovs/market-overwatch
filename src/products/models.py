"""Source-neutral product models shared by every scraper and the layers above."""

from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator


class RawField(BaseModel):
    """One labelled value as the source site shows it; key may be empty."""

    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    value: str

    @field_validator("label", "value")
    @classmethod
    def strip_surrounding_whitespace(cls, text: str) -> str:
        return text.strip()


class ListingRow(BaseModel):
    """One row of a listing page."""

    model_config = ConfigDict(frozen=True)

    source: str
    source_id: str
    url: str
    title: str
    price: Decimal
    currency: str
    row_fields: tuple[RawField, ...]


class ScrapedProduct(BaseModel):
    """A listing row completed with its product page; the description keeps its line breaks."""

    model_config = ConfigDict(frozen=True)

    source: str
    source_id: str
    url: str
    category_path: str
    title: str
    description: str
    price: Decimal
    currency: str
    raw_fields: tuple[RawField, ...]
    scraped_at: AwareDatetime

    @field_validator("description")
    @classmethod
    def strip_surrounding_whitespace(cls, text: str) -> str:
        return text.strip()
