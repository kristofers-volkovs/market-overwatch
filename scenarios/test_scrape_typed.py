from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import text

from scenarios.harness import ScenarioApp, step
from scenarios.harness.fake_discord import ChannelMessage
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    START_LABEL,
    VIDEO_CARD_COLUMNS,
    csv_header,
    csv_rows,
    invoke_scrape,
)
from scenarios.harness.sslv_pages import (
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    FLATS_DETAIL_HTML,
    FLATS_LIST_HTML,
    FLATS_LIST_URL,
    LIST_HTML,
    LIST_URL,
    fixture_list_rows,
    moved_to_category,
    read_fixture,
)

CATEGORY_SEARCH_URL = (
    "https://www.ss.lv/lv/electronics/computers/completing-pc/video"
    "/search-result/sell/?q=3060"
)
SITE_WIDE_SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
DOGS_CATEGORY_PATH = "animals/dogs"
DOGS_LIST_URL = "https://www.ss.lv/lv/animals/dogs/sell/"
ELECTRONICS_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/electronics/"
ANIMALS_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/animals/"
FLATS_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/real-estate/flats/"
SEARCH_HTML = read_fixture("search_list.html")
SEARCH_ADS, _ = fixture_list_rows(html=SEARCH_HTML)
FLAT_COLUMNS = [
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
]
RAW_LABEL_COLUMNS = [
    "Marka",
    "Atmiņas apjoms, Mb",
    "Slots",
    "Stāvoklis",
    "Vieta",
    "Datums",
]
# The values of video_detail.html, every video row's detail page.
VIDEO_CARD_VALUES = {
    "brand": "Gigabyte",
    "model": "Gtx 1060",
    "memory_mb": "3072",
    "slot": "PCI-E",
    "condition": "lietota",
}
VIDEO_POSTED_AT = datetime(2026, 11, 29, 13, 55, tzinfo=UTC)
# The values of flats_detail.html, every flat row's detail page.
FLAT_ROOMS = 4
FLAT_AREA_M2 = Decimal("113")
FLAT_FLOOR = 5
FLAT_TOTAL_FLOORS = 5
CENT = Decimal("0.01")


def detail_category_path(*, detail_url: str) -> str:
    """`electronics/computers/pc` from `https://www.ss.lv/msg/lv/electronics/computers/pc/abc.html`."""
    category_path, _ = detail_url.removeprefix(DETAIL_URL_PREFIX).rsplit("/", 1)
    return category_path


async def scrape_category(*, app: ScenarioApp, url: str) -> ChannelMessage:
    """Invoke /scrape on a category, press Start; the channel message once the scrape ended."""
    prompt = await invoke_scrape(app=app, url=url)
    await app.discord.click(message=prompt, label=START_LABEL)
    message = await app.discord.wait_for_channel_message()
    await app.wait_for_scrape_to_end()
    return message


async def test_scrape_typed_columns(app: ScenarioApp) -> None:
    """
    1. /scrape url:<video>, Start: the CSV has the common columns, then the
       video card columns, no `Marka`; every row is a Gigabyte Gtx 1060, 3072
       MB, PCI-E, lietota, posted 2026-11-29 13:55 UTC, with a location.
    2. /scrape url:<flats riga centre>, Start: the common columns, then the
       flat columns; rooms, floors and area are the saved detail page's, and
       the price per square metre is price over area to two decimals.
    3. /scrape url:<dogs> (the video list moved there), Start: an unmapped
       category gives the common columns, then one column per raw label;
       every row's category is animals/dogs.
    4. /scrape search:rtx 3060: rows from three categories give the common
       columns only; one row per ad row of the saved search page, each with
       its detail page's category.
    5. /scrape url:<video> search:3060: one class, so the video card columns.
    6. The database holds only `alembic_version`.
    """
    app.sslv.serve(url=LIST_URL, html=LIST_HTML)
    app.sslv.serve(url=CATEGORY_SEARCH_URL, html=LIST_HTML)
    app.sslv.serve(url=FLATS_LIST_URL, html=FLATS_LIST_HTML)
    app.sslv.serve(
        url=DOGS_LIST_URL,
        html=moved_to_category(html=LIST_HTML, category_path=DOGS_CATEGORY_PATH),
    )
    app.sslv.serve(url=SITE_WIDE_SEARCH_URL, html=SEARCH_HTML)
    app.sslv.serve_prefix(url_prefix=ELECTRONICS_DETAIL_PREFIX, html=DETAIL_HTML)
    app.sslv.serve_prefix(url_prefix=ANIMALS_DETAIL_PREFIX, html=DETAIL_HTML)
    app.sslv.serve_prefix(url_prefix=FLATS_DETAIL_PREFIX, html=FLATS_DETAIL_HTML)

    with step("1. video cards: the common columns, then the video card columns"):
        message = await scrape_category(app=app, url=LIST_URL)
        video_header = csv_header(message=message)
        assert video_header == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        assert "Marka" not in video_header
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert {
                column: row[column] for column in VIDEO_CARD_COLUMNS
            } == VIDEO_CARD_VALUES
            assert datetime.fromisoformat(row["posted_at"]) == VIDEO_POSTED_AT, row[
                "posted_at"
            ]
            assert row["location"], row["url"]

    with step("2. flats: the common columns, then the flat columns"):
        message = await scrape_category(app=app, url=FLATS_LIST_URL)
        assert csv_header(message=message) == COMMON_COLUMNS + FLAT_COLUMNS
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert int(row["rooms"]) == FLAT_ROOMS
            assert Decimal(row["area_m2"]) == FLAT_AREA_M2
            assert int(row["floor"]) == FLAT_FLOOR
            assert int(row["total_floors"]) == FLAT_TOTAL_FLOORS
            assert Decimal(row["price_per_m2"]) == (
                Decimal(row["price"]) / Decimal(row["area_m2"])
            ).quantize(CENT, ROUND_HALF_UP), row["price_per_m2"]

    with step("3. an unmapped category: the common columns, then raw labels"):
        message = await scrape_category(app=app, url=DOGS_LIST_URL)
        assert csv_header(message=message) == COMMON_COLUMNS + RAW_LABEL_COLUMNS
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert row["category_path"] == DOGS_CATEGORY_PATH, row["url"]

    with step("4. a search across three categories: the common columns only"):
        await invoke_scrape(app=app, search="rtx 3060")
        message = await app.discord.wait_for_channel_message()
        await app.wait_for_scrape_to_end()
        assert csv_header(message=message) == COMMON_COLUMNS
        search_category_paths = [
            detail_category_path(detail_url=ad.url) for ad in SEARCH_ADS
        ]
        assert len(set(search_category_paths)) == 3, search_category_paths
        assert [
            row["category_path"] for row in csv_rows(message=message)
        ] == search_category_paths

    with step("5. a search inside the video category: the video card columns"):
        await invoke_scrape(app=app, url=LIST_URL, search="3060")
        message = await app.discord.wait_for_channel_message()
        await app.wait_for_scrape_to_end()
        assert csv_header(message=message) == video_header

    with step("6. nothing stored"):
        async with app.session_factory() as session:
            tables = await session.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = 'public'"
                )
            )
            assert list(tables) == ["alembic_version"]
