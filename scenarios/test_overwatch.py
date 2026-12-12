import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from scenarios.harness import BotMessage, ScenarioApp, step
from scenarios.harness.driver import (
    BUTTON,
    MESSAGE_REPLY,
    SUBCOMMAND_OPTION,
    UPDATE_MESSAGE_REPLY,
    components_of_type,
)
from scenarios.harness.fake_sslv import FILTER_SEGMENT
from scenarios.harness.filter_prompt import (
    FILTER_LINES,
    add_price_and_condition,
    set_condition_used,
    set_price_maximum,
)
from scenarios.harness.overwatch_command import (
    ADD_LABEL,
    DUPLICATE_TARGET_MESSAGE,
    EMPTY_LIST_MESSAGE,
    OVERWATCH_VIDEO_CSV_FILENAME,
    channel_messages_posted,
    invoke_overwatch_add,
    invoke_overwatch_list,
    list_heading,
    table_counts,
    target_added_message,
)
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    VIDEO_CARD_COLUMNS,
    csv_header,
    csv_rows,
    invoke_scrape,
)
from scenarios.harness.sslv_pages import (
    DETAIL_DESCRIPTION,
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    LIST_HTML,
    LIST_URL,
    VIDEO_CATEGORY_PATH,
    fixture_list_rows,
    read_fixture,
    with_row_price,
)

FILTER_URL = LIST_URL + FILTER_SEGMENT
FILTERED_HTML = read_fixture("video_list_filtered.html")
FILTERED_ADS, _ = fixture_list_rows(html=FILTERED_HTML)
AD_COUNT = len(FILTERED_ADS)
SEARCH_HTML = read_fixture("search_list.html")
SITE_WIDE_SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
SEARCH_CSV_FILENAME = re.compile(r"sslv-search-\d{8}-\d{6}\.csv")
TARGET_PARTS = f"<{LIST_URL}>, filters {FILTER_LINES}"
ADD_PROMPT = f"Filters for <{LIST_URL}>\nNo filters yet."
TARGET_FIRST_LINE = f"1. video_card · electronics · <{LIST_URL}>"
TARGET_SECOND_LINE = re.compile(
    rf"   filters {re.escape(FILTER_LINES)} · last scan <t:(\d+):f>"
    rf" · products {AD_COUNT}"
)
LIST_BUTTONS = [
    ("CSV 1", False),
    ("Scan 1", False),
    ("Remove 1", False),
    ("◀ Prev", True),
    ("Next ▶", True),
]
SCAN_QUEUED_MESSAGE = "Deep scan of target 1 queued."
CHANGED_PRICE = Decimal(999)
# (key, minimum, maximum, value) of Cena max 300 and Stāv. lietota.
STORED_FILTERS = {("topt[8]", None, "300", None), ("opt[352]", None, None, "6752")}


def buttons(*, message: BotMessage) -> list[tuple[str, bool]]:
    """Each button's label and whether it is disabled, in order."""
    return [
        (button["label"], bool(button.get("disabled")))
        for button in components_of_type(rows=message.components, component_type=BUTTON)
    ]


def sslv_requests_since(*, app: ScenarioApp, start: int) -> list[tuple[str, str]]:
    return [(request.method, str(request.url)) for request in app.sslv.requests[start:]]


def detail_requests_since(*, app: ScenarioApp, start: int) -> list[str]:
    return [
        url
        for _, url in sslv_requests_since(app=app, start=start)
        if url.startswith(DETAIL_URL_PREFIX)
    ]


async def fetch_all(
    *, app: ScenarioApp, sql: str, **parameters: Any
) -> list[tuple[Any, ...]]:
    async with app.session_factory() as session:
        result = await session.execute(text(sql), parameters)
        return [tuple(row) for row in result]


async def latest_scan_stats(*, app: ScenarioApp) -> dict[str, Any]:
    [(stats,)] = await fetch_all(
        app=app, sql="SELECT stats FROM scans ORDER BY id DESC LIMIT 1"
    )
    return dict(stats)


async def test_overwatch_target(app: ScenarioApp) -> None:
    """
    1. Boot: /overwatch is registered with subcommands add (url, search) and
       list.
    2. /overwatch add url:<video>: the prompt heading names the list with no
       page count and has an Add button; Cena max 300 and Stāv. lietota, Add:
       the confirmation. No channel message arrives. After the scan: one
       target holding both filters and the list URL; one deep, finished scan
       with N new products (N the saved filtered page's ads); N products of
       the video path, N snapshots with the saved description, N reads.
       After Add ss.lv saw the list (field names), the filter session
       (GET, POST, GET of filter/), then the N detail pages.
    3. The same target again, filters picked in the other order: refused as
       already watched; no table changed; ss.lv saw only the form request.
    4. /overwatch list: ephemeral, page 1/1, the target's two lines with its
       filters, last scan and N products; CSV 1, Scan 1, Remove 1, Prev and
       Next disabled.
    5. CSV 1: the list is redrawn; a channel message with one
       sslv-video-overwatch-... file, the common and video card columns, the
       filtered page's ads in order, each scraped_at its snapshot's
       created_at.
    6. Scan 1: queued; after it, 2N reads and still N snapshots; the scan saw
       N products, fetched no detail page and wrote no snapshot.
    7. One row's price changed on the served filtered page, Scan 1: N + 1
       snapshots, one detail request for that ad; its newest read points at
       the new snapshot, its first snapshot still holds the old price.
    8. /scrape search:rtx 3060: its CSV arrives; no table changed, no scan row.
    9. Remove 1: the confirmation; Back: the list again; Remove 1, Remove: the
       empty list, no buttons. The target is marked deleted, its products,
       snapshots, reads and scans stay. Adding the same target again is
       accepted.
    """
    app.sslv.serve(url=LIST_URL, html=LIST_HTML)
    app.sslv.serve_filter(list_url=LIST_URL, html=FILTERED_HTML)
    app.sslv.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)
    app.sslv.serve(url=SITE_WIDE_SEARCH_URL, html=SEARCH_HTML)
    filtered_ids = [ad.source_id for ad in FILTERED_ADS]

    with step("1. boot: /overwatch has subcommands add (url, search) and list"):
        [overwatch] = [
            command
            for command in app.discord.registered_commands
            if command["name"] == "overwatch"
        ]
        subcommands = {
            option["name"]: option
            for option in overwatch["options"]
            if option["type"] == SUBCOMMAND_OPTION
        }
        assert list(subcommands) == ["add", "list"]
        assert [option["name"] for option in subcommands["add"]["options"]] == [
            "url",
            "search",
        ]
        assert subcommands["list"].get("options", []) == []

    with step("2. add a filtered target: confirmation, one deep scan, no message"):
        prompt = await invoke_overwatch_add(app=app, url=LIST_URL)
        assert prompt.content == ADD_PROMPT
        assert (ADD_LABEL, False) in buttons(message=prompt)
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        requests_before = len(app.sslv.requests)
        added = await app.discord.click(message=prompt, label=ADD_LABEL)
        assert added.type == UPDATE_MESSAGE_REPLY
        assert added.content == target_added_message(parts=TARGET_PARTS)
        await app.wait_for_scans_to_end()
        assert channel_messages_posted(app=app) == 0

        [(filters, payload)] = await fetch_all(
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
        assert await fetch_all(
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
        assert await fetch_all(
            app=app, sql="SELECT DISTINCT description FROM snapshots"
        ) == [(DETAIL_DESCRIPTION,)]
        assert await fetch_all(
            app=app, sql="SELECT DISTINCT category_path FROM products"
        ) == [(VIDEO_CATEGORY_PATH,)]
        assert sslv_requests_since(app=app, start=requests_before) == [
            ("GET", LIST_URL),
            ("GET", FILTER_URL),
            ("POST", FILTER_URL),
            ("GET", FILTER_URL),
            *(("GET", ad.url) for ad in FILTERED_ADS),
        ]

    with step("3. the same target with filters in the other order is refused"):
        counts_before = await table_counts(app=app)
        requests_before = len(app.sslv.requests)
        prompt = await invoke_overwatch_add(app=app, url=LIST_URL)
        prompt = await set_condition_used(app=app, prompt=prompt)
        prompt = await set_price_maximum(app=app, prompt=prompt, maximum="300")
        refused = await app.discord.click(message=prompt, label=ADD_LABEL)
        assert refused.content == DUPLICATE_TARGET_MESSAGE
        await app.wait_for_scans_to_end()
        assert await table_counts(app=app) == counts_before
        assert sslv_requests_since(app=app, start=requests_before) == [
            ("GET", LIST_URL)
        ]

    with step("4. /overwatch list shows the target with its scan and products"):
        listing = await invoke_overwatch_list(app=app)
        heading, first_line, second_line = listing.content.splitlines()
        assert heading == list_heading(page=1, page_count=1)
        assert first_line == TARGET_FIRST_LINE
        second_line_match = TARGET_SECOND_LINE.fullmatch(second_line)
        assert second_line_match is not None, second_line
        [(finished_at,)] = await fetch_all(app=app, sql="SELECT finished_at FROM scans")
        assert int(second_line_match.group(1)) == int(finished_at.timestamp())
        assert buttons(message=listing) == LIST_BUTTONS

    with step("5. CSV 1 posts the target's products, scraped_at per snapshot"):
        csv_reply = await app.discord.click(message=listing, label="CSV 1")
        listing = app.discord.message_from(reply=csv_reply, previous=listing)
        assert buttons(message=listing) == LIST_BUTTONS
        message = await app.discord.wait_for_channel_message()
        assert message.content == (
            f"Overwatch CSV, target 1: {TARGET_PARTS} | products {AD_COUNT}"
        )
        [filename] = message.files
        assert OVERWATCH_VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert channel_messages_posted(app=app) == 1
        assert csv_header(message=message) == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        rows = csv_rows(message=message)
        assert [row["source_id"] for row in rows] == filtered_ids
        created_at_by_source_id = dict(
            await fetch_all(
                app=app,
                sql="SELECT p.source_id, s.created_at FROM snapshots s"
                " JOIN products p ON p.id = s.product_id",
            )
        )
        for row in rows:
            assert (
                datetime.fromisoformat(row["scraped_at"])
                == created_at_by_source_id[row["source_id"]]
            ), row["source_id"]

    with step("6. Scan 1 writes reads only: no detail page, no snapshot"):
        requests_before = len(app.sslv.requests)
        scan_reply = await app.discord.click(message=listing, label="Scan 1")
        assert (scan_reply.type, scan_reply.ephemeral, scan_reply.content) == (
            MESSAGE_REPLY,
            True,
            SCAN_QUEUED_MESSAGE,
        )
        await app.wait_for_scans_to_end()
        counts = await table_counts(app=app)
        assert (counts["reads"], counts["snapshots"], counts["scans"]) == (
            2 * AD_COUNT,
            AD_COUNT,
            2,
        )
        stats = await latest_scan_stats(app=app)
        assert (
            stats["seen_products"],
            stats["details_fetched"],
            stats["snapshots_written"],
        ) == (AD_COUNT, 0, 0)
        assert detail_requests_since(app=app, start=requests_before) == []
        assert channel_messages_posted(app=app) == 1

    with step("7. a changed price makes one new snapshot from one detail page"):
        changed = FILTERED_ADS[0]
        [(old_price,)] = await fetch_all(
            app=app,
            sql="SELECT s.price FROM snapshots s JOIN products p ON p.id = s.product_id"
            " WHERE p.source_id = :source_id",
            source_id=changed.source_id,
        )
        assert old_price != CHANGED_PRICE
        app.sslv.serve_filter(
            list_url=LIST_URL,
            html=with_row_price(
                html=FILTERED_HTML,
                source_id=changed.source_id,
                price_text=f"{CHANGED_PRICE}  €",
            ),
        )
        requests_before = len(app.sslv.requests)
        scan_reply = await app.discord.click(message=listing, label="Scan 1")
        assert scan_reply.content == SCAN_QUEUED_MESSAGE
        await app.wait_for_scans_to_end()
        counts = await table_counts(app=app)
        assert (counts["snapshots"], counts["reads"]) == (
            AD_COUNT + 1,
            3 * AD_COUNT,
        )
        assert detail_requests_since(app=app, start=requests_before) == [changed.url]
        assert channel_messages_posted(app=app) == 1
        snapshots = await fetch_all(
            app=app,
            sql="SELECT s.id, s.price FROM snapshots s"
            " JOIN products p ON p.id = s.product_id"
            " WHERE p.source_id = :source_id ORDER BY s.id",
            source_id=changed.source_id,
        )
        [(first_snapshot_id, first_price), (new_snapshot_id, new_price)] = snapshots
        assert (first_price, new_price) == (old_price, CHANGED_PRICE)
        [(newest_read_snapshot_id,)] = await fetch_all(
            app=app,
            sql="SELECT r.snapshot_id FROM reads r"
            " JOIN products p ON p.id = r.product_id"
            " WHERE p.source_id = :source_id ORDER BY r.id DESC LIMIT 1",
            source_id=changed.source_id,
        )
        assert newest_read_snapshot_id == new_snapshot_id != first_snapshot_id

    with step("8. /scrape search posts its CSV and writes nothing"):
        counts_before = await table_counts(app=app)
        await invoke_scrape(app=app, search="rtx 3060")
        message = await app.discord.wait_for_channel_message()
        [filename] = message.files
        assert SEARCH_CSV_FILENAME.fullmatch(filename), filename
        await app.wait_for_scans_to_end()
        assert await table_counts(app=app) == counts_before

    with step("9. Remove 1 after Back: the list empties, the rows stay"):
        counts_before = await table_counts(app=app)
        listing = await invoke_overwatch_list(app=app)
        _, *target_lines = listing.content.splitlines()
        confirm_reply = await app.discord.click(message=listing, label="Remove 1")
        confirmation = app.discord.message_from(reply=confirm_reply, previous=listing)
        assert confirmation.content == "\n".join(["Remove target 1?", *target_lines])
        assert buttons(message=confirmation) == [("Remove", False), ("Back", False)]
        back_reply = await app.discord.click(message=confirmation, label="Back")
        listing = app.discord.message_from(reply=back_reply, previous=confirmation)
        assert listing.content == "\n".join(
            [list_heading(page=1, page_count=1), *target_lines]
        )
        assert buttons(message=listing) == LIST_BUTTONS
        confirm_reply = await app.discord.click(message=listing, label="Remove 1")
        confirmation = app.discord.message_from(reply=confirm_reply, previous=listing)
        removed_reply = await app.discord.click(message=confirmation, label="Remove")
        removed = app.discord.message_from(reply=removed_reply, previous=confirmation)
        assert (removed.content, removed.components) == (EMPTY_LIST_MESSAGE, [])
        [(is_deleted, deleted_at)] = await fetch_all(
            app=app, sql="SELECT is_deleted, deleted_at FROM overwatch_targets"
        )
        assert is_deleted is True
        assert deleted_at is not None
        assert await table_counts(app=app) == counts_before

        prompt = await invoke_overwatch_add(app=app, url=LIST_URL)
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        added = await app.discord.click(message=prompt, label=ADD_LABEL)
        assert added.content == target_added_message(parts=TARGET_PARTS)
        await app.wait_for_scans_to_end()
        assert await fetch_all(
            app=app,
            sql="SELECT is_deleted FROM overwatch_targets ORDER BY id",
        ) == [(True,), (False,)]
