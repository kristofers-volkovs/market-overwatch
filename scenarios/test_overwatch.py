import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownButton
from scenarios.harness.discord.rules import SEND_MESSAGE, SUBCOMMAND
from scenarios.harness.filter_prompt import (
    FILTER_SUMMARY,
    add_price_and_condition,
    set_condition_used,
    set_price_maximum,
)
from scenarios.harness.overwatch_command import (
    ADD_LABEL,
    DUPLICATE_TARGET_MESSAGE,
    EMPTY_LIST_MESSAGE,
    OVERWATCH_VIDEO_CSV_FILENAME,
    run_overwatch_add,
    run_overwatch_list,
    table_counts,
)
from scenarios.harness.redraw import click_to_redraw
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    SEARCH_CSV_FILENAME,
    VIDEO_CARD_COLUMNS,
    csv_header,
    csv_rows,
    run_scrape,
)
from scenarios.harness.sslv_pages import (
    DETAIL_DESCRIPTION,
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    FILTER_URL,
    FILTERED_ADS,
    FILTERED_HTML,
    LIST_HTML,
    LIST_URL,
    SEARCH_HTML,
    SITE_WIDE_SEARCH_URL,
    VIDEO_CATEGORY_PATH,
    with_row_price,
)

AD_COUNT = len(FILTERED_ADS)
TARGET_PARTS = f"<{LIST_URL}>, filters {FILTER_SUMMARY}"
TARGET_ADDED_MESSAGE = (
    f"Target added: {TARGET_PARTS}. A deep scan of up to 20 pages is queued;"
    " its data will be under /overwatch list."
)
NO_FILTERS_ADD_PROMPT = f"Filters for <{LIST_URL}>\nNo filters yet."
TARGET_TEXT = re.compile(
    re.escape(
        f"### [Video card]({LIST_URL})\n"
        "-# electronics / computers / completing-pc / video\n"
        f"**Filters:** {FILTER_SUMMARY}\n"
        f"**Saved ads:** {AD_COUNT} · **Last scan:** "
    )
    + r"<t:(\d+):f>"
)
LIST_BUTTONS = [
    ShownButton(label="Get CSV", disabled=False),
    ShownButton(label="Scan now", disabled=False),
    ShownButton(label="Stop watching", disabled=False),
]
CONFIRMATION_BUTTONS = [
    ShownButton(label="Stop watching", disabled=False),
    ShownButton(label="Keep it", disabled=False),
]
SCAN_QUEUED_MESSAGE = f"Scan of **Video card** ({FILTER_SUMMARY}) queued."
CHANGED_PRICE = Decimal(999)
# (key, minimum, maximum, value) of Cena max 300 and Stāv. lietota.
STORED_FILTERS = {("topt[8]", None, "300", None), ("opt[352]", None, None, "6752")}


def detail_requests(*, app: ScenarioApp, since: int) -> list[str]:
    return [
        url
        for _, url in app.sslv.requested(since=since)
        if url.startswith(DETAIL_URL_PREFIX)
    ]


async def query_rows(
    *, app: ScenarioApp, sql: str, **parameters: Any
) -> list[tuple[Any, ...]]:
    async with app.session_factory() as session:
        result = await session.execute(text(sql), parameters)
        return [tuple(row) for row in result]


async def test_overwatch_target(app: ScenarioApp) -> None:
    """
    1. Boot: /overwatch is registered with subcommands add (url, search) and
       list.
    2. /overwatch add url:<video>: the prompt heading names the list with no
       page count and has an Add button; Stāv. lietota and Cena max 300, Add:
       the confirmation. No channel message arrives. After the scan: one
       target holding both filters and the list URL; one deep, finished scan
       with N new products (N the saved filtered page's ads); N products of
       the video path, N snapshots with the saved description, N reads.
       After Add ss.lv saw the list (field names), the filter session
       (GET, POST, GET of filter/), then the N detail pages.
    3. The same target again, filters picked in the other order: refused as
       already watched; no table changed; ss.lv saw only the form request.
    4. /overwatch list: ephemeral, the target's name linked, its category,
       filters, N saved ads and last scan; Get CSV, Scan now, Stop watching.
    5. Get CSV: the list is redrawn; a channel message with one
       sslv-video-overwatch-... file, the common and video card columns, the
       filtered page's ads in order, each scraped_at its snapshot's
       created_at.
    6. Scan now: queued; after it, 2N reads and still N snapshots; the scan saw
       N products; ss.lv saw no detail page.
    7. One row's price changed on the served filtered page, Scan now: N + 1
       snapshots, one detail request for that ad; its newest read points at
       the new snapshot, its first snapshot still holds the old price.
    8. Scan now held at ss.lv, then /scrape search:rtx 3060: queued behind that
       scan. Released, the CSV arrives; the tables hold what the scan wrote
       (N reads, one scan row) and nothing of the scrape.
    9. Stop watching on a new list: the question, in its place.
    10. Keep it: the list again; Stop watching, twice: the empty list, no buttons. The
       target is marked deleted, its products, snapshots, reads and scans stay.
    """
    app.sslv.serve(url=LIST_URL, html=LIST_HTML)
    app.sslv.serve_filter(list_url=LIST_URL, html=FILTERED_HTML)
    app.sslv.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)
    app.sslv.serve(url=SITE_WIDE_SEARCH_URL, html=SEARCH_HTML)

    async with app.step(
        "1. boot: /overwatch has subcommands add (url, search) and list"
    ):
        [overwatch] = [
            command for command in app.server.commands if command["name"] == "overwatch"
        ]
        subcommands = {
            option["name"]: option
            for option in overwatch["options"]
            if option["type"] == SUBCOMMAND
        }
        assert list(subcommands) == ["add", "list"]
        assert [option["name"] for option in subcommands["add"]["options"]] == [
            "url",
            "search",
        ]
        assert subcommands["list"].get("options", []) == []

    async with app.step(
        "2. add a filtered target: confirmation, one deep scan, no message"
    ):
        prompt = await run_overwatch_add(app=app, url=LIST_URL)
        assert prompt.content == NO_FILTERS_ADD_PROMPT
        add_button = ShownButton(label=ADD_LABEL, disabled=False)
        assert add_button in await prompt.buttons()
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        requests_before = len(app.sslv.requests)
        await click_to_redraw(message=prompt, label=ADD_LABEL)
        assert prompt.content == TARGET_ADDED_MESSAGE
        await app.wait_for_scans_to_end()
        assert len(app.server.channel_messages) == 0

        [(filters, payload)] = await query_rows(
            app=app, sql="SELECT filters, payload FROM overwatch_targets"
        )
        assert {
            (
                filter_value["key"],
                filter_value["minimum"],
                filter_value["maximum"],
                filter_value["value"],
            )
            for filter_value in filters
        } == STORED_FILTERS
        assert payload == {"list_url": LIST_URL}
        assert await query_rows(
            app=app,
            sql="SELECT kind, status, stats->>'new_products' FROM scans",
        ) == [("deep", "finished", str(AD_COUNT))]
        assert await table_counts(app=app) == {
            "overwatch_targets": 1,
            "products": AD_COUNT,
            "snapshots": AD_COUNT,
            "reads": AD_COUNT,
            "scans": 1,
        }
        assert await query_rows(
            app=app, sql="SELECT DISTINCT description FROM snapshots"
        ) == [(DETAIL_DESCRIPTION,)]
        assert await query_rows(
            app=app, sql="SELECT DISTINCT category_path FROM products"
        ) == [(VIDEO_CATEGORY_PATH,)]
        assert app.sslv.requested(since=requests_before) == [
            ("GET", LIST_URL),
            ("GET", FILTER_URL),
            ("POST", FILTER_URL),
            ("GET", FILTER_URL),
            *(("GET", ad.url) for ad in FILTERED_ADS),
        ]

    async with app.step(
        "3. the same target with filters in the other order is refused"
    ):
        counts_before = await table_counts(app=app)
        requests_before = len(app.sslv.requests)
        prompt = await run_overwatch_add(app=app, url=LIST_URL)
        prompt = await set_price_maximum(app=app, prompt=prompt)
        prompt = await set_condition_used(prompt)
        await click_to_redraw(message=prompt, label=ADD_LABEL)
        assert prompt.content == DUPLICATE_TARGET_MESSAGE
        assert await prompt.text() == DUPLICATE_TARGET_MESSAGE
        await app.wait_for_scans_to_end()
        assert await table_counts(app=app) == counts_before
        assert app.sslv.requested(since=requests_before) == [("GET", LIST_URL)]

    async with app.step(
        "4. /overwatch list shows the target with its scan and products"
    ):
        listing = await run_overwatch_list(app=app)
        heading, target_text, _ = listing.texts
        assert heading == "## Watched targets"
        target_text_match = TARGET_TEXT.fullmatch(target_text)
        assert target_text_match is not None, target_text
        [(finished_at,)] = await query_rows(
            app=app, sql="SELECT finished_at FROM scans"
        )
        assert int(target_text_match.group(1)) == int(finished_at.timestamp())
        shown_lines = (await listing.text()).splitlines()
        assert shown_lines[:2] == ["Watched targets", "Video card"]
        assert f"Filters: {FILTER_SUMMARY}" in shown_lines
        assert await listing.buttons() == LIST_BUTTONS

    async with app.step(
        "5. Get CSV posts the target's products, scraped_at per snapshot"
    ):
        listed = listing.texts
        await click_to_redraw(message=listing, label="Get CSV")
        assert listing.texts == listed
        assert await listing.buttons() == LIST_BUTTONS
        message = await app.owner.next_channel_message()
        assert message.content == (
            f"Overwatch CSV: {TARGET_PARTS} | products {AD_COUNT}"
        )
        [filename] = message.files
        assert OVERWATCH_VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert filename in await message.text()
        assert len(app.server.channel_messages) == 1
        assert csv_header(message=message) == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        rows = csv_rows(message=message)
        assert [row["source_id"] for row in rows] == [
            ad.source_id for ad in FILTERED_ADS
        ]
        created_at_by_source_id = dict(
            await query_rows(
                app=app,
                sql="SELECT products.source_id, snapshots.created_at FROM snapshots"
                " JOIN products ON products.id = snapshots.product_id",
            )
        )
        for row in rows:
            assert (
                datetime.fromisoformat(row["scraped_at"])
                == created_at_by_source_id[row["source_id"]]
            ), row["source_id"]

    async with app.step("6. Scan now writes reads only: no detail page, no snapshot"):
        requests_before = len(app.sslv.requests)
        queued = await listing.click(label="Scan now")
        assert (queued.callback_type, queued.ephemeral, queued.content) == (
            SEND_MESSAGE,
            True,
            SCAN_QUEUED_MESSAGE,
        )
        assert await queued.text() == SCAN_QUEUED_MESSAGE.replace("**", "")
        await app.wait_for_scans_to_end()
        counts = await table_counts(app=app)
        assert (counts["reads"], counts["snapshots"], counts["scans"]) == (
            2 * AD_COUNT,
            AD_COUNT,
            2,
        )
        assert await query_rows(
            app=app,
            sql="SELECT stats->>'seen_products' FROM scans ORDER BY id DESC LIMIT 1",
        ) == [(str(AD_COUNT),)]
        assert detail_requests(app=app, since=requests_before) == []

    async with app.step(
        "7. a changed price makes one new snapshot from one detail page"
    ):
        changed_ad = FILTERED_ADS[0]
        [(old_price,)] = await query_rows(
            app=app,
            sql="SELECT snapshots.price FROM snapshots JOIN products"
            " ON products.id = snapshots.product_id"
            " WHERE products.source_id = :source_id",
            source_id=changed_ad.source_id,
        )
        assert old_price != CHANGED_PRICE
        app.sslv.serve_filter(
            list_url=LIST_URL,
            html=with_row_price(
                html=FILTERED_HTML,
                source_id=changed_ad.source_id,
                price_text=f"{CHANGED_PRICE}  €",
            ),
        )
        requests_before = len(app.sslv.requests)
        queued = await listing.click(label="Scan now")
        assert queued.content == SCAN_QUEUED_MESSAGE
        assert await queued.text() == SCAN_QUEUED_MESSAGE.replace("**", "")
        await app.wait_for_scans_to_end()
        counts = await table_counts(app=app)
        assert (counts["snapshots"], counts["reads"]) == (
            AD_COUNT + 1,
            3 * AD_COUNT,
        )
        assert detail_requests(app=app, since=requests_before) == [changed_ad.url]
        snapshots = await query_rows(
            app=app,
            sql="SELECT snapshots.id, snapshots.price FROM snapshots"
            " JOIN products ON products.id = snapshots.product_id"
            " WHERE products.source_id = :source_id ORDER BY snapshots.id",
            source_id=changed_ad.source_id,
        )
        [(_, first_price), (new_snapshot_id, new_price)] = snapshots
        assert (first_price, new_price) == (old_price, CHANGED_PRICE)
        [(newest_read_snapshot_id,)] = await query_rows(
            app=app,
            sql="SELECT reads.snapshot_id FROM reads"
            " JOIN products ON products.id = reads.product_id"
            " WHERE products.source_id = :source_id ORDER BY reads.id DESC LIMIT 1",
            source_id=changed_ad.source_id,
        )
        assert newest_read_snapshot_id == new_snapshot_id

    async with app.step(
        "8. /scrape waits behind a scan, posts its CSV, writes nothing"
    ):
        counts_before = await table_counts(app=app)
        app.sslv.pause()
        await listing.click(label="Scan now")
        reply = await run_scrape(app=app, search="rtx 3060")
        assert reply.content.startswith("Scrape queued behind 1 scan(s): ")
        app.sslv.resume()
        message = await app.owner.next_channel_message()
        [filename] = message.files
        assert SEARCH_CSV_FILENAME.fullmatch(filename), filename
        await app.wait_for_scans_to_end()
        assert await table_counts(app=app) == {
            **counts_before,
            "reads": counts_before["reads"] + AD_COUNT,
            "scans": counts_before["scans"] + 1,
        }

    async with app.step("9. Stop watching asks first"):
        counts_before = await table_counts(app=app)
        listing = await run_overwatch_list(app=app)
        listed = listing.texts
        _, target_text, _ = listed
        await click_to_redraw(message=listing, label="Stop watching")
        assert listing.texts[:2] == ["## Stop watching this target?", target_text]
        assert await listing.buttons() == CONFIRMATION_BUTTONS

    async with app.step("10. confirmed after Keep it: the list empties, the rows stay"):
        await click_to_redraw(message=listing, label="Keep it")
        assert listing.texts == listed
        assert await listing.buttons() == LIST_BUTTONS
        await click_to_redraw(message=listing, label="Stop watching")
        await click_to_redraw(message=listing, label="Stop watching")
        assert listing.texts == [EMPTY_LIST_MESSAGE]
        assert await listing.text() == EMPTY_LIST_MESSAGE
        assert await listing.buttons() == []
        [(is_deleted, deleted_at)] = await query_rows(
            app=app, sql="SELECT is_deleted, deleted_at FROM overwatch_targets"
        )
        assert is_deleted is True
        assert deleted_at is not None
        assert await table_counts(app=app) == counts_before
