"""ss.lv raw ad fields to typed products; a value that does not parse leaves its field None."""

import re
from collections.abc import Callable
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, DecimalException
from typing import NamedTuple, TypedDict
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime

from src.products import (
    Flat,
    GenericProduct,
    Product,
    RawField,
    ScrapedProduct,
    VideoCard,
)
from src.scrapers.sslv.detail_parser import LOCATION_KEY, POSTED_AT_KEY

BRAND_AND_MODEL_KEY = "tdo_127"
MEMORY_KEY = "tdo_41"
SLOT_KEY = "tdo_131"
CONDITION_KEY = "tdo_352"
CITY_KEY = "tdo_20"
DISTRICT_KEY = "tdo_856"
STREET_KEY = "tdo_11"
ROOMS_KEY = "tdo_1"
AREA_KEY = "tdo_3"
FLOOR_KEY = "tdo_4"
SERIES_KEY = "tdo_6"
HOUSE_TYPE_KEY = "tdo_2"

GIGABYTE_THRESHOLD = 64
MEGABYTES_PER_GIGABYTE = 1024
POSTED_AT_FORMAT = "%d.%m.%Y %H:%M"
SSLV_TIMEZONE = ZoneInfo("Europe/Riga")
PRICE_PER_M2_STEP = Decimal("0.01")
# Nine digits is past any real count and keeps int() inside its string length limit.
WHOLE_NUMBER = re.compile(r"[0-9]{1,9}")
LEADING_NUMBER = re.compile(r"[0-9]+(?:[.,][0-9]+)?")
FOLLOWING_NUMBER = re.compile(r"\s+[0-9]")
TRAILING_BRACKET_GROUP = re.compile(r"\[[^\[\]]*\]\s*$")
WHITESPACE_RUN = re.compile(r"\s+")

type ProductMapper = Callable[[ScrapedProduct], Product]


class CommonFields(TypedDict):
    source: str
    source_id: str
    url: str
    category_path: str
    title: str
    description: str
    price: Decimal
    currency: str
    scraped_at: AwareDatetime
    posted_at: AwareDatetime | None
    location: str | None
    raw_fields: tuple[RawField, ...]


def map_video_card(scraped: ScrapedProduct) -> VideoCard:
    values = values_by_key(scraped=scraped)
    brand, model = split_brand_and_model(text=values.get(BRAND_AND_MODEL_KEY, ""))
    return VideoCard(
        **common_fields(scraped=scraped),
        brand=brand,
        model=model,
        memory_mb=parse_memory_megabytes(text=values.get(MEMORY_KEY, "")),
        slot=values.get(SLOT_KEY),
        condition=values.get(CONDITION_KEY),
    )


def map_flat(scraped: ScrapedProduct) -> Flat:
    values = values_by_key(scraped=scraped)
    area_m2 = parse_area(text=values.get(AREA_KEY, ""))
    floor, total_floors = parse_floor(text=values.get(FLOOR_KEY, ""))
    return Flat(
        **common_fields(scraped=scraped),
        city=values.get(CITY_KEY),
        district=values.get(DISTRICT_KEY),
        street=strip_map_link(text=values.get(STREET_KEY, "")),
        rooms=parse_whole_number(text=values.get(ROOMS_KEY, "")),
        area_m2=area_m2,
        floor=floor,
        total_floors=total_floors,
        series=values.get(SERIES_KEY),
        house_type=values.get(HOUSE_TYPE_KEY),
        price_per_m2=price_per_square_metre(price=scraped.price, area_m2=area_m2),
    )


def map_generic(scraped: ScrapedProduct) -> GenericProduct:
    return GenericProduct(**common_fields(scraped=scraped))


class CategoryMapping(NamedTuple):
    """The class a category's products get and the function that builds them."""

    product_class: type[Product]
    to_product: ProductMapper


GENERIC_MAPPING = CategoryMapping(product_class=GenericProduct, to_product=map_generic)
CATEGORY_MAPPINGS: dict[str, CategoryMapping] = {
    "electronics/computers/completing-pc/video": CategoryMapping(
        product_class=VideoCard, to_product=map_video_card
    ),
    "real-estate/flats": CategoryMapping(product_class=Flat, to_product=map_flat),
}


def find_mapping(*, category_path: str) -> CategoryMapping:
    """That of the longest prefix matching whole path segments; the generic one without a match."""
    matching = [
        prefix
        for prefix in CATEGORY_MAPPINGS
        if f"{category_path}/".startswith(f"{prefix}/")
    ]
    return CATEGORY_MAPPINGS[max(matching, key=len)] if matching else GENERIC_MAPPING


def common_fields(*, scraped: ScrapedProduct) -> CommonFields:
    values = values_by_key(scraped=scraped)
    return CommonFields(
        source=scraped.source,
        source_id=scraped.source_id,
        url=scraped.url,
        category_path=scraped.category_path,
        title=scraped.title,
        description=scraped.description,
        price=scraped.price,
        currency=scraped.currency,
        scraped_at=scraped.scraped_at,
        posted_at=parse_posted_at(text=values.get(POSTED_AT_KEY, "")),
        location=values.get(LOCATION_KEY),
        raw_fields=scraped.raw_fields,
    )


def values_by_key(*, scraped: ScrapedProduct) -> dict[str, str]:
    """Each key's first non-empty raw value."""
    values: dict[str, str] = {}
    for field in scraped.raw_fields:
        if field.value:
            values.setdefault(field.key, field.value)
    return values


def price_per_square_metre(
    *, price: Decimal, area_m2: Decimal | None
) -> Decimal | None:
    """Price over area to the cent, half up; None without an area or past Decimal's limits."""
    if area_m2 is None:
        return None
    try:
        return (price / area_m2).quantize(PRICE_PER_M2_STEP, ROUND_HALF_UP)
    except DecimalException:
        return None


def parse_posted_at(*, text: str) -> datetime | None:
    try:
        naive = datetime.strptime(text, POSTED_AT_FORMAT)
    except ValueError:
        return None
    return naive.replace(tzinfo=SSLV_TIMEZONE)


def parse_whole_number(*, text: str) -> int | None:
    stripped = text.strip()
    return int(stripped) if WHOLE_NUMBER.fullmatch(stripped) else None


def parse_memory_megabytes(*, text: str) -> int | None:
    """Below GIGABYTE_THRESHOLD the number is gigabytes, else megabytes as written."""
    number = parse_whole_number(text=text)
    if not number:
        return None
    return number * MEGABYTES_PER_GIGABYTE if number < GIGABYTE_THRESHOLD else number


def parse_area(*, text: str) -> Decimal | None:
    """The leading number; None when another follows it, as in `1 200 m²`."""
    match = LEADING_NUMBER.match(text)
    if match is None or FOLLOWING_NUMBER.match(text, match.end()) is not None:
        return None
    area = Decimal(match.group().replace(",", "."))
    return area or None


def parse_floor(*, text: str) -> tuple[int | None, int | None]:
    """Floor and total floors from `floor/total[/lifts]`."""
    parts = text.split("/")
    floor = parse_whole_number(text=parts[0])
    total_floors = parse_whole_number(text=parts[1]) if len(parts) > 1 else None
    return floor, total_floors


def split_brand_and_model(*, text: str) -> tuple[str | None, str | None]:
    words = text.split(maxsplit=1)
    brand = words[0] if words else None
    model = words[1] if len(words) > 1 else None
    return brand, model


def strip_map_link(*, text: str) -> str | None:
    """The street without its trailing map link (sslv_site.md "Detail Page")."""
    without_link = TRAILING_BRACKET_GROUP.sub("", text)
    return WHITESPACE_RUN.sub(" ", without_link).strip() or None
