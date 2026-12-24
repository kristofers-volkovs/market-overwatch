from scenarios.harness.legacy.app import ScenarioApp
from scenarios.harness.legacy.commands import invoke_scrape
from scenarios.harness.legacy.fake_discord import ChannelMessage
from scenarios.harness.legacy.steps import step
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    START_LABEL,
    csv_header,
    csv_rows,
)
from scenarios.harness.sslv_pages import (
    DETAIL_HTML,
    LIST_HTML,
    VIDEO_CATEGORY_PATH,
    read_fixture,
)

FLATS_LIST_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
FLATS_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/real-estate/flats/"
DOGS_CATEGORY_PATH = "animals/dogs"
DOGS_LIST_URL = "https://www.ss.lv/lv/animals/dogs/sell/"
DOGS_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/animals/dogs/"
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
# flats_detail.html's values, typed.
FLAT_VALUES = {"rooms": "4", "area_m2": "113", "floor": "5", "total_floors": "5"}
RAW_LABEL_COLUMNS = [
    "Marka",
    "Atmiņas apjoms, Mb",
    "Slots",
    "Stāvoklis",
    "Vieta",
    "Datums",
]


async def scrape_category(*, app: ScenarioApp, url: str) -> ChannelMessage:
    """Invoke /scrape on a category, press Start; the channel message once the scrape ended."""
    prompt = await invoke_scrape(app=app, url=url)
    await app.discord.click(message=prompt, label=START_LABEL)
    message = await app.discord.wait_for_channel_message()
    await app.wait_for_scans_to_end()
    return message


async def test_scrape_typed_columns(legacy_app: ScenarioApp) -> None:
    """
    1. /scrape url:<flats riga centre>, Start: the common columns, then the
       flat columns; rooms, area and floors are the saved detail page's, as
       plain numbers, and every row has a price per square metre.
    2. /scrape url:<dogs> (the saved video pages moved there), Start: an
       unmapped category gives the common columns, then one column per raw
       label.
    """
    legacy_app.sslv.serve(url=FLATS_LIST_URL, html=read_fixture("flats_list.html"))
    legacy_app.sslv.serve_prefix(
        url_prefix=FLATS_DETAIL_PREFIX, html=read_fixture("flats_detail.html")
    )
    legacy_app.sslv.serve(
        url=DOGS_LIST_URL,
        html=LIST_HTML.replace(VIDEO_CATEGORY_PATH, DOGS_CATEGORY_PATH),
    )
    legacy_app.sslv.serve_prefix(url_prefix=DOGS_DETAIL_PREFIX, html=DETAIL_HTML)

    with step("1. flats: the common columns, then the flat columns"):
        message = await scrape_category(app=legacy_app, url=FLATS_LIST_URL)
        assert csv_header(message=message) == COMMON_COLUMNS + FLAT_COLUMNS
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert {column: row[column] for column in FLAT_VALUES} == FLAT_VALUES
            assert row["price_per_m2"], row["url"]

    with step("2. an unmapped category: the common columns, then raw labels"):
        message = await scrape_category(app=legacy_app, url=DOGS_LIST_URL)
        assert csv_header(message=message) == COMMON_COLUMNS + RAW_LABEL_COLUMNS
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert row["category_path"] == DOGS_CATEGORY_PATH, row["url"]
