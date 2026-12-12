"""ss.lv raw ad fields to typed products; a value that does not parse leaves its field None."""

import re
from collections.abc import Callable
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, DecimalException
from typing import TypedDict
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
CATEGORY_SEPARATOR = "/"
FLOOR_SEPARATOR = "/"
PRICE_PER_M2_STEP = Decimal("0.01")
WHOLE_NUMBER = re.compile(r"[0-9]+")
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
    brand, model = split_brand_and_model(
        text=read_text(scraped=scraped, key=BRAND_AND_MODEL_KEY) or ""
    )
    memory = read_text(scraped=scraped, key=MEMORY_KEY) or ""
    return VideoCard(
        **common_fields(scraped=scraped),
        brand=brand,
        model=model,
        memory_mb=parse_memory_megabytes(text=memory),
        slot=read_text(scraped=scraped, key=SLOT_KEY),
        condition=read_text(scraped=scraped, key=CONDITION_KEY),
    )


def map_flat(scraped: ScrapedProduct) -> Flat:
    rooms = read_text(scraped=scraped, key=ROOMS_KEY) or ""
    area_m2 = parse_area(text=read_text(scraped=scraped, key=AREA_KEY) or "")
    floor, total_floors = parse_floor(
        text=read_text(scraped=scraped, key=FLOOR_KEY) or ""
    )
    street = read_text(scraped=scraped, key=STREET_KEY) or ""
    return Flat(
        **common_fields(scraped=scraped),
        city=read_text(scraped=scraped, key=CITY_KEY),
        district=read_text(scraped=scraped, key=DISTRICT_KEY),
        street=strip_map_link(text=street),
        rooms=parse_whole_number(text=rooms),
        area_m2=area_m2,
        floor=floor,
        total_floors=total_floors,
        series=read_text(scraped=scraped, key=SERIES_KEY),
        house_type=read_text(scraped=scraped, key=HOUSE_TYPE_KEY),
        price_per_m2=(
            price_per_square_metre(price=scraped.price, area_m2=area_m2)
            if area_m2 is not None
            else None
        ),
    )


def map_generic(scraped: ScrapedProduct) -> GenericProduct:
    return GenericProduct(**common_fields(scraped=scraped))


CATEGORY_MAPPERS: dict[str, ProductMapper] = {
    "electronics/computers/completing-pc/video": map_video_card,
    "real-estate/flats": map_flat,
}


def find_mapper(*, category_path: str) -> ProductMapper:
    """The mapper of the longest matching whole-segment prefix; map_generic without one."""
    path_segments = path_segments_of(path=category_path)
    best_mapper: ProductMapper = map_generic
    best_length = 0
    for prefix, mapper in CATEGORY_MAPPERS.items():
        prefix_segments = path_segments_of(path=prefix)
        if (
            len(prefix_segments) > best_length
            and path_segments[: len(prefix_segments)] == prefix_segments
        ):
            best_mapper = mapper
            best_length = len(prefix_segments)
    return best_mapper


def path_segments_of(*, path: str) -> list[str]:
    return [segment for segment in path.split(CATEGORY_SEPARATOR) if segment]


def common_fields(*, scraped: ScrapedProduct) -> CommonFields:
    posted_at = read_text(scraped=scraped, key=POSTED_AT_KEY)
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
        posted_at=parse_posted_at(text=posted_at) if posted_at else None,
        location=read_text(scraped=scraped, key=LOCATION_KEY),
        raw_fields=scraped.raw_fields,
    )


def find_raw_field(*, scraped: ScrapedProduct, key: str) -> RawField | None:
    """The first raw field with that key."""
    return next((field for field in scraped.raw_fields if field.key == key), None)


def read_text(*, scraped: ScrapedProduct, key: str) -> str | None:
    """The first raw value with that key; an empty value is None."""
    field = find_raw_field(scraped=scraped, key=key)
    return (field.value or None) if field is not None else None


def price_per_square_metre(*, price: Decimal, area_m2: Decimal) -> Decimal | None:
    """Price over area to the cent, half up; None past Decimal's limits."""
    try:
        return (price / area_m2).quantize(PRICE_PER_M2_STEP, ROUND_HALF_UP)
    except DecimalException:
        return None


def parse_posted_at(*, text: str) -> datetime | None:
    try:
        naive = datetime.strptime(text.strip(), POSTED_AT_FORMAT)
    except ValueError:
        return None
    return naive.replace(tzinfo=SSLV_TIMEZONE)


def parse_whole_number(*, text: str) -> int | None:
    stripped = text.strip()
    if WHOLE_NUMBER.fullmatch(stripped) is None:
        return None
    try:
        return int(stripped)
    except ValueError:  # past Python's integer string length limit
        return None


def parse_memory_megabytes(*, text: str) -> int | None:
    """Below GIGABYTE_THRESHOLD the number is gigabytes, else megabytes as written."""
    number = parse_whole_number(text=text)
    if number is None or number == 0:
        return None
    return number * MEGABYTES_PER_GIGABYTE if number < GIGABYTE_THRESHOLD else number


def parse_area(*, text: str) -> Decimal | None:
    """The leading number; None when another follows it, as in `1 200 m²`."""
    stripped = text.strip()
    match = LEADING_NUMBER.match(stripped)
    if match is None or FOLLOWING_NUMBER.match(stripped, match.end()) is not None:
        return None
    area = Decimal(match.group().replace(",", "."))
    return area if area != 0 else None


def parse_floor(*, text: str) -> tuple[int | None, int | None]:
    """Floor and total floors from `floor/total[/lifts]`."""
    parts = text.split(FLOOR_SEPARATOR)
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
    collapsed = WHITESPACE_RUN.sub(" ", without_link).strip()
    return collapsed or None
