from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.filter_prompt import ADD_FILTER
from scenarios.harness.redraw import click_to_redraw
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    START_LABEL,
    csv_header,
    csv_rows,
    run_scrape,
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


async def scrape_category(*, app: ScenarioApp, url: str) -> ShownMessage:
    """Type /scrape on a category, press Start; the channel message once the scrape ended."""
    prompt = await run_scrape(app=app, url=url)
    await click_to_redraw(message=prompt, label=START_LABEL)
    message = await app.discord.next_channel_message()
    await app.wait_for_scans_to_end()
    return message


async def test_scrape_typed_columns(app: ScenarioApp) -> None:
    """
    1. /scrape url:<flats riga centre>: a range filter, Istabas, is picked in two
       selects that may be left empty, a minimum and a maximum. Not started.
    2. The same command again, Start: the common columns, then the flat
       columns; rooms, area and floors are the saved detail page's, as plain
       numbers, and every row has a price per square metre.
    3. /scrape url:<dogs> (the saved video pages moved there), Start: an
       unmapped category gives the common columns, then one column per raw
       label.
    """
    app.sslv.serve(url=FLATS_LIST_URL, html=read_fixture("flats_list.html"))
    app.sslv.serve_prefix(
        url_prefix=FLATS_DETAIL_PREFIX, html=read_fixture("flats_detail.html")
    )
    app.sslv.serve(
        url=DOGS_LIST_URL,
        html=LIST_HTML.replace(VIDEO_CATEGORY_PATH, DOGS_CATEGORY_PATH),
    )
    app.sslv.serve_prefix(url_prefix=DOGS_DETAIL_PREFIX, html=DETAIL_HTML)

    async with app.step("1. rooms from 2 to 4 are picked in two selects"):
        prompt = await run_scrape(app=app, url=FLATS_LIST_URL)
        await prompt.choose(placeholder=ADD_FILTER, option="Istabas")
        await prompt.choose(placeholder="Istabas: minimum", option="2")
        await prompt.choose(placeholder="Istabas: maximum", option="4")
        await click_to_redraw(message=prompt, label="Set")
        assert (await prompt.text()).endswith("\n  Istabas: 2 to 4")

    async with app.step("2. flats: the common columns, then the flat columns"):
        message = await scrape_category(app=app, url=FLATS_LIST_URL)
        assert csv_header(message=message) == COMMON_COLUMNS + FLAT_COLUMNS
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert {column: row[column] for column in FLAT_VALUES} == FLAT_VALUES
            assert row["price_per_m2"], row["url"]

    async with app.step("3. an unmapped category: the common columns, then raw labels"):
        message = await scrape_category(app=app, url=DOGS_LIST_URL)
        assert csv_header(message=message) == COMMON_COLUMNS + RAW_LABEL_COLUMNS
        rows = csv_rows(message=message)
        assert rows
        for row in rows:
            assert row["category_path"] == DOGS_CATEGORY_PATH, row["url"]
