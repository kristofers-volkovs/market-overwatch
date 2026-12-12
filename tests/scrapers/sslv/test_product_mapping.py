from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.products import (
    Flat,
    GenericProduct,
    Product,
    RawField,
    ScrapedProduct,
    VideoCard,
)
from src.scrapers.sslv import product_mapping
from src.scrapers.sslv.detail_parser import (
    LOCATION_KEY,
    POSTED_AT_KEY,
    parse_detail_page,
)
from src.scrapers.sslv.product_mapping import (
    find_mapper,
    map_flat,
    map_generic,
    map_video_card,
    parse_area,
    parse_floor,
    parse_memory_megabytes,
    parse_posted_at,
    price_per_square_metre,
    split_brand_and_model,
    strip_map_link,
)
from src.scrapers.sslv.urls import category_path_from_detail_url
from tests.scrapers.sslv.conftest import read_fixture

VIDEO_DETAIL_URL = (
    "https://www.ss.lv/msg/lv/electronics/computers/completing-pc/video/bjboeb.html"
)
FLATS_DETAIL_URL = "https://www.ss.lv/msg/lv/real-estate/flats/riga/centre/acxbe.html"
GENERIC_DETAIL_URL = "https://www.ss.lv/msg/lv/electronics/computers/pc/abcde.html"
SCRAPED_AT = datetime(2026, 12, 12, 11, 0, tzinfo=UTC)
FLAT_FIELDS = (
    RawField(key="tdo_20", label="Pilsēta:", value="Rīga"),
    RawField(key="tdo_856", label="Rajons:", value="centrs"),
    RawField(key="tdo_11", label="Iela:", value="Kungu 25  [ Karte ]"),
    RawField(key="tdo_1", label="Istabas:", value="4"),
    RawField(key="tdo_3", label="Platība:", value="113 m²"),
    RawField(key="tdo_4", label="Stāvs:", value="5/5/lifts"),
    RawField(key="tdo_6", label="Sērija:", value="Jaun."),
    RawField(key="tdo_2", label="Mājas tips:", value="Paneļu - ķieģeļu"),
)


def scraped_product(
    *,
    url: str,
    raw_fields: tuple[RawField, ...],
    price: Decimal = Decimal(100),
    description: str = "Apraksts.",
) -> ScrapedProduct:
    return ScrapedProduct(
        source="sslv",
        source_id=url.rsplit("/", 1)[-1].removesuffix(".html"),
        url=url,
        category_path=category_path_from_detail_url(url=url),
        title="Virsraksts",
        description=description,
        price=price,
        currency="EUR",
        raw_fields=raw_fields,
        scraped_at=SCRAPED_AT,
    )


def scraped_from_fixture(*, name: str, url: str) -> ScrapedProduct:
    detail = parse_detail_page(html=read_fixture(name), page_url=url)
    return scraped_product(
        url=url,
        raw_fields=detail.raw_fields,
        price=detail.price,
        description=detail.description,
    )


def fields_without(*, key: str) -> tuple[RawField, ...]:
    return tuple(field for field in FLAT_FIELDS if field.key != key)


def assert_common_fields(*, product: Product, scraped: ScrapedProduct) -> None:
    assert product.source == scraped.source
    assert product.source_id == scraped.source_id
    assert product.url == scraped.url
    assert product.category_path == scraped.category_path
    assert product.title == scraped.title
    assert product.description == scraped.description
    assert product.price == scraped.price
    assert product.currency == scraped.currency
    assert product.scraped_at == scraped.scraped_at
    assert product.raw_fields == scraped.raw_fields


class TestMapVideoCard:
    def test_saved_page(self) -> None:
        scraped = scraped_from_fixture(name="video_detail.html", url=VIDEO_DETAIL_URL)

        video_card = map_video_card(scraped)

        assert isinstance(video_card, VideoCard)
        assert video_card.brand == "Gigabyte"
        assert video_card.model == "Gtx 1060"
        assert video_card.memory_mb == 3072
        assert video_card.slot == "PCI-E"
        assert video_card.condition == "lietota"
        assert video_card.posted_at == datetime(2026, 11, 29, 13, 55, tzinfo=UTC)
        assert video_card.location == "Rīga"
        assert_common_fields(product=video_card, scraped=scraped)

    def test_missing_key_gives_none(self) -> None:
        scraped = scraped_product(
            url=VIDEO_DETAIL_URL,
            raw_fields=(
                RawField(key="tdo_41", label="Atmiņa:", value="8"),
                RawField(key="tdo_131", label="Slots:", value="PCI-E"),
            ),
        )

        video_card = map_video_card(scraped)

        assert video_card.brand is None
        assert video_card.model is None
        assert video_card.condition is None
        assert video_card.posted_at is None
        assert video_card.location is None
        assert video_card.memory_mb == 8192
        assert video_card.slot == "PCI-E"

    def test_first_of_duplicate_keys_wins(self) -> None:
        scraped = scraped_product(
            url=VIDEO_DETAIL_URL,
            raw_fields=(
                RawField(key="tdo_41", label="Atmiņa:", value="8"),
                RawField(key="tdo_41", label="Atmiņa:", value="4096"),
                RawField(key="tdo_131", label="Slots:", value="PCI-E"),
                RawField(key="tdo_131", label="Slots:", value="AGP"),
            ),
        )

        video_card = map_video_card(scraped)

        assert video_card.memory_mb == 8192
        assert video_card.slot == "PCI-E"


class TestMapFlat:
    def test_saved_page(self) -> None:
        scraped = scraped_from_fixture(name="flats_detail.html", url=FLATS_DETAIL_URL)

        flat = map_flat(scraped)

        assert isinstance(flat, Flat)
        assert flat.city == "Rīga"
        assert flat.district == "centrs"
        assert flat.street == "Kungu 25"
        assert flat.rooms == 4
        assert flat.area_m2 == Decimal(113)
        assert flat.floor == 5
        assert flat.total_floors == 5
        assert flat.series == "Jaun."
        assert flat.house_type == "Paneļu - ķieģeļu"
        assert flat.price == Decimal(326830)
        assert flat.price_per_m2 == Decimal("2892.30")
        assert flat.posted_at == datetime(2026, 12, 12, 10, 40, tzinfo=UTC)
        assert flat.location == "Rīga"
        assert_common_fields(product=flat, scraped=scraped)

    def test_no_area_gives_no_price_per_m2(self) -> None:
        scraped = scraped_product(
            url=FLATS_DETAIL_URL, raw_fields=fields_without(key="tdo_3")
        )

        flat = map_flat(scraped)

        assert flat.area_m2 is None
        assert flat.price_per_m2 is None
        assert flat.rooms == 4

    @pytest.mark.parametrize(
        ("area", "price"),
        [
            ("0,00000000000000000000001", Decimal(326830)),
            ("113 m²", Decimal(10) ** 30),
        ],
    )
    def test_extreme_price_per_m2_gives_none(self, area: str, price: Decimal) -> None:
        scraped = scraped_product(
            url=FLATS_DETAIL_URL,
            raw_fields=(
                RawField(key="tdo_3", label="Platība:", value=area),
                *fields_without(key="tdo_3"),
            ),
            price=price,
        )

        flat = map_flat(scraped)

        assert flat.price_per_m2 is None
        assert flat.area_m2 is not None
        assert flat.rooms == 4

    def test_price_per_m2_past_the_exponent_limit_gives_none(self) -> None:
        price_per_m2 = price_per_square_metre(
            price=Decimal(326830), area_m2=Decimal("1E-1000001")
        )

        assert price_per_m2 is None

    def test_rooms_that_is_no_number(self) -> None:
        scraped = scraped_product(
            url=FLATS_DETAIL_URL,
            raw_fields=(
                RawField(key="tdo_1", label="Istabas:", value="Citi"),
                *fields_without(key="tdo_1"),
            ),
        )

        flat = map_flat(scraped)

        assert flat.rooms is None
        assert flat.city == "Rīga"
        assert flat.area_m2 == Decimal(113)
        assert flat.floor == 5
        assert flat.house_type == "Paneļu - ķieģeļu"

    def test_missing_key_gives_none(self) -> None:
        scraped = scraped_product(
            url=FLATS_DETAIL_URL, raw_fields=fields_without(key="tdo_11")
        )

        flat = map_flat(scraped)

        assert flat.street is None
        assert flat.city == "Rīga"
        assert flat.posted_at is None
        assert flat.location is None

    def test_first_of_duplicate_keys_wins(self) -> None:
        scraped = scraped_product(
            url=FLATS_DETAIL_URL,
            raw_fields=(
                *FLAT_FIELDS,
                RawField(key="tdo_1", label="Istabas:", value="2"),
                RawField(key="tdo_20", label="Pilsēta:", value="Jūrmala"),
            ),
        )

        flat = map_flat(scraped)

        assert flat.rooms == 4
        assert flat.city == "Rīga"


class TestMapGeneric:
    def test_keeps_common_fields_and_raw_fields(self) -> None:
        scraped = scraped_product(
            url=GENERIC_DETAIL_URL,
            raw_fields=(
                RawField(key="tdo_99", label="Procesors:", value="Intel"),
                RawField(key=LOCATION_KEY, label="Vieta:", value="Liepāja"),
                RawField(key=POSTED_AT_KEY, label="Datums:", value="30.06.2026 12:00"),
            ),
        )

        product = map_generic(scraped)

        assert isinstance(product, GenericProduct)
        assert product.posted_at == datetime(2026, 6, 30, 9, 0, tzinfo=UTC)
        assert product.location == "Liepāja"
        assert_common_fields(product=product, scraped=scraped)


class TestStripMapLink:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Kungu 25  [ Karte ]", "Kungu 25"),
            ("Brīvības 10 [Karte]", "Brīvības 10"),
            ("Kungu 25", "Kungu 25"),
            ("", None),
            ("[ Karte ]", None),
        ],
    )
    def test_strips(self, text: str, expected: str | None) -> None:
        assert strip_map_link(text=text) == expected


class TestParseMemoryMegabytes:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("8192", 8192),
            ("8000", 8000),
            ("16", 16384),
            ("63", 64512),
            ("64", 64),
            ("0", None),
            ("", None),
            ("8 GB", None),
        ],
    )
    def test_parses(self, text: str, expected: int | None) -> None:
        assert parse_memory_megabytes(text=text) == expected


class TestParsePostedAt:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("30.06.2026 12:00", datetime(2026, 6, 30, 9, 0, tzinfo=UTC)),
            ("29.11.2026 15:55", datetime(2026, 11, 29, 13, 55, tzinfo=UTC)),
        ],
    )
    def test_reads_riga_time(self, text: str, expected: datetime) -> None:
        assert parse_posted_at(text=text) == expected

    @pytest.mark.parametrize("text", ["31.02.2026 10:00", "", "vakar"])
    def test_unreadable_gives_none(self, text: str) -> None:
        assert parse_posted_at(text=text) is None


class TestParseArea:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("28", Decimal(28)),
            ("28 m²", Decimal(28)),
            ("18,2 m²", Decimal("18.2")),
            ("18.2", Decimal("18.2")),
            ("113 m²", Decimal(113)),
        ],
    )
    def test_parses(self, text: str, expected: Decimal) -> None:
        assert parse_area(text=text) == expected

    @pytest.mark.parametrize("text", ["0", "", "liels", "1 200 m²", "1 200"])
    def test_unreadable_gives_none(self, text: str) -> None:
        assert parse_area(text=text) is None


class TestParseFloor:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("1/5", (1, 5)),
            ("3/5/lifts", (3, 5)),
            ("3", (3, None)),
            ("x/5", (None, 5)),
            ("", (None, None)),
        ],
    )
    def test_parses(self, text: str, expected: tuple[int | None, int | None]) -> None:
        assert parse_floor(text=text) == expected


class TestSplitBrandAndModel:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("MSI Rtx 5060 ti", ("MSI", "Rtx 5060 ti")),
            ("Asus", ("Asus", None)),
            ("", (None, None)),
        ],
    )
    def test_splits(self, text: str, expected: tuple[str | None, str | None]) -> None:
        assert split_brand_and_model(text=text) == expected


class TestFindMapper:
    @pytest.mark.parametrize(
        ("category_path", "expected"),
        [
            ("electronics/computers/completing-pc/video", map_video_card),
            ("real-estate/flats", map_flat),
            ("real-estate/flats/riga/centre", map_flat),
            ("real-estate/flats-abroad", map_generic),
            ("electronics/computers/pc", map_generic),
            ("", map_generic),
        ],
    )
    def test_finds(
        self, category_path: str, expected: product_mapping.ProductMapper
    ) -> None:
        assert find_mapper(category_path=category_path) is expected

    def test_longest_prefix_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            product_mapping,
            "CATEGORY_MAPPERS",
            {"a": map_video_card, "a/b": map_flat},
        )

        assert find_mapper(category_path="a/b/c") is map_flat
        assert find_mapper(category_path="a/c") is map_video_card
