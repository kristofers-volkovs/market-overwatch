import re
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal

from scenarios.harness.app import ScenarioApp
from scenarios.harness.redraw import click_to_redraw
from scenarios.harness.scrape_command import (
    COMMON_COLUMNS,
    NO_FILTERS_PROMPT,
    SEARCH_CSV_FILENAME,
    START_LABEL,
    STARTED_TAIL,
    VIDEO_CARD_COLUMNS,
    VIDEO_CSV_FILENAME,
    csv_header,
    csv_rows,
    run_scrape,
)
from scenarios.harness.sslv_pages import (
    DETAIL_DESCRIPTION,
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    LIST_HTML,
    LIST_URL,
    SEARCH_HTML,
    SITE_WIDE_SEARCH_URL,
    VIDEO_CATEGORY_PATH,
    fixture_list_rows,
)

PASTED_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/today-5/buy/page2.html"
SEARCH_URL = "https://www.ss.lv/lv/search-result/?q=rtx"
FOREIGN_URL = "https://example.com/lv/x/"
UNSERVED_LIST_URL = "https://www.ss.lv/lv/transport/cars/sell/"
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


def is_in_order(*, part: Sequence[str], whole: Sequence[str]) -> bool:
    """The whole has every text of the part in the same order, with others between."""
    remaining = iter(whole)
    return all(text in remaining for text in part)


async def start_scrape(*, app: ScenarioApp, **options: str | int) -> str:
    """Type /scrape on a category, press Start on its filter prompt; the started text."""
    prompt = await run_scrape(app=app, **options)
    await click_to_redraw(message=prompt, label=START_LABEL)
    return prompt.content


async def test_scrape_to_csv(app: ScenarioApp) -> None:
    """
    1. Boot: /scrape takes url, search and pages.
    2. A detail URL, a search URL and a foreign URL are refused at once, without
       touching ss.lv.
    3. A pasted URL in another shape (period, buy, page 2) opens the filter
       prompt of the category's sell list; with ss.lv paused, Start starts a
       scrape of it, 1 page.
    4. A second /scrape, a search, starts beside the first: its reply says that
       it may take longer.
    5. ss.lv resumes; the summary and CSV arrive as a channel message. One
       detail page fails with 404: it is reported and its row left out. The
       CSV has the common columns, then the video card columns. The search's
       summary and CSV arrive too.
    6. Beside the search, ss.lv saw the list page twice (the filter form, then
       the list), then each row's detail page in list order; no cookie sent,
       the settings' User-Agent on every request.
    7. Each row carries the detail page's description as written, line breaks
       kept.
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

    async with app.step("1. boot: /scrape takes url, search, pages"):
        [scrape] = [
            command for command in app.server.commands if command["name"] == "scrape"
        ]
        assert scrape["description"] == (
            "Scrape an ss.lv category or search and post the ads as CSV."
        )
        assert [
            (
                option["name"],
                option["type"],
                option["required"],
                option.get("min_value"),
                option.get("max_value"),
            )
            for option in scrape["options"]
        ] == [
            ("url", 3, False, None, None),
            ("search", 3, False, None, None),
            ("pages", 4, False, 1, 20),
        ]

    async with app.step("2. a detail, a search and a foreign URL are refused at once"):
        for bad_url in (FIXTURE_ADS[0].url, SEARCH_URL, FOREIGN_URL):
            refused = await run_scrape(app=app, url=bad_url)
            assert refused.content.startswith("Cannot scrape that URL:"), (
                refused.content
            )
            shown = await refused.text()
            if bad_url == FOREIGN_URL:
                # The page also marks the preview of the link in this refusal.
                assert refused.content in shown
            else:
                assert shown == refused.content
            assert not await refused.has_components(), bad_url
        assert app.sslv.requests == []

    async with app.step(
        "3. a pasted URL in another shape starts a scrape of the sell list"
    ):
        prompt = await run_scrape(app=app, url=PASTED_URL)
        assert prompt.content == NO_FILTERS_PROMPT
        app.sslv.pause()
        await click_to_redraw(message=prompt, label=START_LABEL)
        assert prompt.content == f"Scrape started: <{LIST_URL}>{STARTED_TAIL}"

    async with app.step("4. a second /scrape starts beside the first"):
        # A search reads no filter form, so no handler is held by the pause.
        search_reply = await run_scrape(app=app, search="rtx 3060")
        assert search_reply.content == (
            f"Scrape started: <{SITE_WIDE_SEARCH_URL}>, search rtx 3060, 1 page(s),"
            " about 1 min, longer while 1 other scan(s) run."
            " The CSV will be posted in this channel."
        )

    async with app.step("5. the summary and CSV arrive as a channel message"):
        app.sslv.resume()
        # Whichever scrape ends first posts first.
        messages = [await app.owner.next_channel_message() for _ in range(2)]
        messages.sort(key=lambda posted: "| search " in posted.content)
        message, search_message = messages
        first_line, *error_lines = message.content.splitlines()
        assert summary_line(opening="Scrape finished:", errors=1).fullmatch(
            first_line
        ), first_line
        assert [line[: len(DETAIL_FAILURE_LINE)] for line in error_lines] == [
            DETAIL_FAILURE_LINE
        ]
        [filename] = message.files
        assert VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert filename in await message.text()
        [csv_bytes] = message.files.values()
        assert csv_header(message=message) == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        rows = csv_rows(message=message)
        assert len(rows) == ROW_COUNT - 1
        for row in rows:
            assert row["source"] == "sslv"
            assert row["category_path"] == VIDEO_CATEGORY_PATH
            assert Decimal(row["price"]) > 0, row["price"]
            assert row["currency"] == "EUR"
            assert row["description"] == DETAIL_DESCRIPTION
            assert row["brand"] == "Gigabyte"
            assert row["memory_mb"] == "3072"
        assert [row["source_id"] for row in rows] == [
            ad.source_id for ad in FETCHED_ADS
        ]
        assert [row["url"] for row in rows] == [ad.url for ad in FETCHED_ADS]
        assert rows[0]["title"] == FIXTURE_ADS[0].title
        assert search_message.content.startswith(
            f"Scrape finished: {SITE_WIDE_SEARCH_URL} | search rtx 3060 | pages 1 | "
        ), search_message.content
        [search_filename] = search_message.files
        assert SEARCH_CSV_FILENAME.fullmatch(search_filename), search_filename
        assert search_filename in await search_message.text()
        await app.wait_for_scans_to_end()

    async with app.step("6. ss.lv was used politely"):
        list_scrape = [LIST_URL, LIST_URL, *(ad.url for ad in FIXTURE_ADS)]
        search_ads, _ = fixture_list_rows(html=SEARCH_HTML)
        search_scrape = [SITE_WIDE_SEARCH_URL, *(ad.url for ad in search_ads)]
        methods, requested_urls = zip(*app.sslv.requested(), strict=True)
        assert set(methods) == {"GET"}
        # The two took turns, and each kept its order. Some ads are in both.
        assert Counter(requested_urls) == Counter(list_scrape + search_scrape)
        assert is_in_order(part=list_scrape, whole=requested_urls)
        assert is_in_order(part=search_scrape, whole=requested_urls)
        for request in app.sslv.requests:
            assert "cookie" not in request.headers, request.url
            assert request.headers["user-agent"] == app.settings.SSLV_USER_AGENT

    async with app.step("7. the description as written"):
        assert DETAIL_DESCRIPTION.replace("\n", "<br>") in DETAIL_HTML
        assert DETAIL_DESCRIPTION.encode("utf-8") in csv_bytes

    async with app.step("8. a failed list page gives a partial result"):
        app.sslv.fail(url=LIST_URL + "page2.html", status_code=404)
        requests_before = len(app.sslv.requests)
        started_text = await start_scrape(app=app, url=LIST_URL, pages=20)
        assert ", 20 page(s), " in started_text, started_text
        message = await app.owner.next_channel_message()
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
        assert app.sslv.requested(since=requests_before) == [
            ("GET", LIST_URL),
            ("GET", LIST_URL),
            ("GET", LIST_URL + "page2.html"),
            *(("GET", ad.url) for ad in FIXTURE_ADS),
        ]

    async with app.step("9. an unserved category still cannot be read"):
        requests_before = len(app.sslv.requests)
        refused = await run_scrape(app=app, url=UNSERVED_LIST_URL)
        assert refused.content == (
            "Could not read the filters for that category. See the log."
        )
        assert await refused.text() == refused.content
        assert not await refused.has_components()
        assert app.sslv.requested(since=requests_before) == [("GET", UNSERVED_LIST_URL)]
