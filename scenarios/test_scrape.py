import re
from decimal import Decimal

from sqlalchemy import text

from scenarios.harness import ScenarioApp, step
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    NO_FILTERS_PROMPT,
    START_LABEL,
    STARTED_TAIL,
    VIDEO_CARD_COLUMNS,
    VIDEO_CSV_FILENAME,
    csv_header,
    csv_rows,
    invoke_scrape,
)
from scenarios.harness.sslv_pages import (
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    LIST_HTML,
    LIST_URL,
    VIDEO_CATEGORY_PATH,
    fixture_list_rows,
    read_fixture,
)

PASTED_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/today-5/buy/page2.html"
SEARCH_URL = "https://www.ss.lv/lv/search-result/?q=rtx"
SITE_WIDE_SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
SEARCH_HTML = read_fixture("search_list.html")
SEARCH_CSV_FILENAME = re.compile(r"sslv-search-\d{8}-\d{6}\.csv")
FOREIGN_URL = "https://example.com/lv/x/"
STORAGE_TABLES = ("overwatch_targets", "products", "snapshots", "reads", "scans")
UNSERVED_LIST_URL = "https://www.ss.lv/lv/transport/cars/sell/"
# The synthetic description in video_detail.html, its `<br>` breaks as newlines.
FIXTURE_DESCRIPTION = (
    "Pārdodu video karti, strādā bez problēmām.\n"
    "Spēlēm vairs nelietoju, kastītes nav.\n"
    "Apskate pēc vienošanās."
)
FIXTURE_ADS, BANNER_ROW_COUNT = fixture_list_rows(html=LIST_HTML)
ROW_COUNT = len(FIXTURE_ADS)
FAILING_DETAIL_URL = FIXTURE_ADS[1].url
FETCHED_ADS = [ad for ad in FIXTURE_ADS if ad.url != FAILING_DETAIL_URL]
DETAIL_FAILURE_LINE = f"- SslvError: HTTP 404 | url={FAILING_DETAIL_URL}"


def summary_line(*, opening: str, errors: int) -> re.Pattern[str]:
    """The first summary line after reading page 1 of the video list only.

    Banner rows count as rows seen and as skipped `not_an_ad`.
    """
    return re.compile(
        re.escape(
            f"{opening} {LIST_URL} | pages 1"
            f" | rows {ROW_COUNT + BANNER_ROW_COUNT}"
            f" | products {ROW_COUNT - 1}"
            f" | skipped {BANNER_ROW_COUNT} (not_an_ad {BANNER_ROW_COUNT})"
            f" | errors {errors} | "
        )
        + r"\d+ s"
    )


async def start_scrape(*, app: ScenarioApp, **options: str | int) -> str:
    """Invoke /scrape on a category, press Start on its filter prompt; the started text."""
    prompt = await invoke_scrape(app=app, **options)
    started = await app.discord.click(message=prompt, label=START_LABEL)
    assert started.content is not None, prompt.content
    return started.content


async def test_scrape_to_csv(app: ScenarioApp) -> None:
    """
    1. Boot: /ping, /scrape and /overwatch are registered with their options.
    2. A detail URL, a search URL and a foreign URL are refused at once, without
       touching ss.lv.
    3. A pasted URL in another shape (period, buy, page 2) opens the filter
       prompt of the category's sell list; with ss.lv paused, Start starts a
       scrape of it, 1 page.
    4. A second /scrape, a search, waits while the first runs: its reply says
       it is queued behind 1 scan.
    5. ss.lv resumes; the summary and CSV arrive as a channel message. One
       detail page fails with 404: it is reported and its row left out. The
       CSV has the common columns, then the video card columns. Then the
       queued search's summary and CSV arrive.
    6. Before the search, ss.lv saw the list page twice (the filter form, then
       the list), then each row's detail page in list order; no cookie sent,
       the settings' User-Agent on every request.
    7. Each row carries the detail page's description as written, line breaks
       kept; nothing stored in the database.
    8. With 20 pages asked and page 2 failing, the result is partial: page 1's
       rows still arrive as a CSV, and page 3 is never requested. Every list
       page is read before any detail page.
    9. An unserved category still cannot be read: its filter form fails, so
       nothing starts.
    """
    app.sslv.serve(url=LIST_URL, html=LIST_HTML)
    app.sslv.serve(url=SITE_WIDE_SEARCH_URL, html=SEARCH_HTML)
    app.sslv.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)
    app.sslv.fail(url=FAILING_DETAIL_URL, status_code=404)

    with step(
        "1. boot: /ping, /scrape and /overwatch registered, /scrape takes url, search, pages"
    ):
        commands = {
            command["name"]: command for command in app.discord.registered_commands
        }
        assert list(commands) == ["ping", "scrape", "overwatch"]
        assert [
            (
                option["name"],
                option["type"],
                option["required"],
                option.get("min_value"),
                option.get("max_value"),
            )
            for option in commands["scrape"]["options"]
        ] == [
            ("url", 3, False, None, None),
            ("search", 3, False, None, None),
            ("pages", 4, False, 1, 20),
        ]

    with step("2. a detail, a search and a foreign URL are refused at once"):
        for bad_url in (FIXTURE_ADS[0].url, SEARCH_URL, FOREIGN_URL):
            refused = await invoke_scrape(app=app, url=bad_url)
            assert refused.content.startswith("Cannot scrape that URL:"), (
                refused.content
            )
            assert refused.components == [], bad_url
        assert app.sslv.requests == []

    with step("3. a pasted URL in another shape starts a scrape of the sell list"):
        prompt = await invoke_scrape(app=app, url=PASTED_URL)
        assert prompt.content == NO_FILTERS_PROMPT
        app.sslv.pause()
        started = await app.discord.click(message=prompt, label=START_LABEL)
        assert started.content == f"Scrape started: <{LIST_URL}>{STARTED_TAIL}"

    with step("4. a second /scrape waits while the first runs"):
        # A search reads no filter form, so no handler is held by the pause.
        queued = await invoke_scrape(app=app, search="rtx 3060")
        assert queued.content == (
            f"Scrape queued behind 1 scan(s): <{SITE_WIDE_SEARCH_URL}>,"
            " search rtx 3060, 1 page(s)."
            " The CSV will be posted in this channel when its turn comes."
        )

    with step("5. the summary and CSV arrive as a channel message"):
        app.sslv.resume()
        message = await app.discord.wait_for_channel_message()
        first_line, *error_lines = message.content.splitlines()
        assert summary_line(opening="Scrape finished:", errors=1).fullmatch(
            first_line
        ), first_line
        assert [line[: len(DETAIL_FAILURE_LINE)] for line in error_lines] == [
            DETAIL_FAILURE_LINE
        ]
        [filename] = message.files
        assert VIDEO_CSV_FILENAME.fullmatch(filename), filename
        [csv_bytes] = message.files.values()
        assert csv_header(message=message) == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        rows = csv_rows(message=message)
        assert len(rows) == ROW_COUNT - 1
        for row in rows:
            assert row["source"] == "sslv"
            assert row["category_path"] == VIDEO_CATEGORY_PATH
            assert Decimal(row["price"]) > 0, row["price"]
            assert row["currency"] == "EUR"
            assert row["description"] == FIXTURE_DESCRIPTION
            assert row["brand"] == "Gigabyte"
            assert row["memory_mb"] == "3072"
        assert [row["source_id"] for row in rows] == [
            ad.source_id for ad in FETCHED_ADS
        ]
        assert [row["url"] for row in rows] == [ad.url for ad in FETCHED_ADS]
        assert rows[0]["title"] == FIXTURE_ADS[0].title
        search_message = await app.discord.wait_for_channel_message()
        assert search_message.content.startswith(
            f"Scrape finished: {SITE_WIDE_SEARCH_URL} | search rtx 3060 | pages 1 | "
        ), search_message.content
        [search_filename] = search_message.files
        assert SEARCH_CSV_FILENAME.fullmatch(search_filename), search_filename
        await app.wait_for_scans_to_end()

    with step("6. ss.lv was used politely"):
        first_scrape_urls = [LIST_URL, LIST_URL, *(ad.url for ad in FIXTURE_ADS)]
        first_scrape_requests = app.sslv.requests[: len(first_scrape_urls)]
        assert [
            str(request.url) for request in first_scrape_requests
        ] == first_scrape_urls
        assert str(app.sslv.requests[len(first_scrape_urls)].url) == (
            SITE_WIDE_SEARCH_URL
        )
        for request in app.sslv.requests:
            assert "cookie" not in request.headers, request.url
            assert request.headers["user-agent"] == app.settings.SSLV_USER_AGENT

    with step("7. the description as written, nothing stored"):
        assert FIXTURE_DESCRIPTION.replace("\n", "<br>") in DETAIL_HTML
        assert FIXTURE_DESCRIPTION.encode("utf-8") in csv_bytes
        async with app.session_factory() as session:
            tables = await session.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = 'public'"
                )
            )
            assert set(tables) == {"alembic_version", *STORAGE_TABLES}
            for table_name in STORAGE_TABLES:
                row_count = await session.scalar(
                    text(f"SELECT count(*) FROM {table_name}")
                )
                assert row_count == 0, table_name

    with step("8. a failed list page gives a partial result"):
        app.sslv.fail(url=LIST_URL + "page2.html", status_code=404)
        requests_before = len(app.sslv.requests)
        started_text = await start_scrape(app=app, url=LIST_URL, pages=20)
        assert ", 20 page(s), " in started_text, started_text
        message = await app.discord.wait_for_channel_message()
        first_line, *error_lines = message.content.splitlines()
        assert summary_line(
            opening="Scrape stopped early (a list page failed):", errors=2
        ).fullmatch(first_line), first_line
        assert error_lines[0].startswith(
            f"- SslvError: HTTP 404 | url={LIST_URL}page2.html"
        ), error_lines
        assert error_lines[1].startswith(DETAIL_FAILURE_LINE), error_lines
        assert len(csv_rows(message=message)) == ROW_COUNT - 1
        await app.wait_for_scans_to_end()
        assert [
            str(request.url) for request in app.sslv.requests[requests_before:]
        ] == [
            LIST_URL,
            LIST_URL,
            LIST_URL + "page2.html",
            *(ad.url for ad in FIXTURE_ADS),
        ]

    with step("9. an unserved category still cannot be read"):
        requests_before = len(app.sslv.requests)
        refused = await invoke_scrape(app=app, url=UNSERVED_LIST_URL)
        assert refused.content == (
            "Could not read the filters for that category. See the log."
        )
        assert refused.components == []
        assert [
            str(request.url) for request in app.sslv.requests[requests_before:]
        ] == [UNSERVED_LIST_URL]
