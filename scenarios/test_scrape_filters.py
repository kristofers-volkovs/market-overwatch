from scenarios.harness.app import ScenarioApp
from scenarios.harness.fake_sslv import SESSION_COOKIE_NAME, request_cookies
from scenarios.harness.filter_prompt import (
    ADD_FILTER,
    FILTER_LINES,
    MAXIMUM,
    PRICE,
    add_price_and_condition,
)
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
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    FILTER_URL,
    FILTERED_ADS,
    FILTERED_HTML,
    LIST_HTML,
    LIST_URL,
    SEARCH_HTML,
    SITE_WIDE_SEARCH_URL,
)

CATEGORY_SEARCH_URL = (
    "https://www.ss.lv/lv/electronics/computers/completing-pc/video"
    "/search-result/sell/?q=3060"
)
FIELD_LABELS = ["Cena", "Marka", "Modelis", "Apjoms, Mb", "Slots", "Stāv."]
FILTERED_PROMPT = (
    f"Filters for <{LIST_URL}>, 1 page(s)\n  Stāv.: lietota\n  Cena: max 300"
)
FILTER_FIELD_NAMES = {
    "topt[8][min]",
    "topt[8][max]",
    "opt[127]",
    "topt[24]",
    "topt[41][min]",
    "topt[41][max]",
    "opt[131]",
    "opt[352]",
}
FILTER_SID_COOKIE_NAME = "sid"


async def test_scrape_with_filters_and_search(app: ScenarioApp) -> None:
    """
    1. /scrape url:<video>: the prompt lists no filters; "Add filter" offers
       Cena, Marka, Modelis, "Apjoms, Mb", Slots, Stāv.
    2. Pick Cena, submit maximum `abc`: a short refusal, the prompt unchanged.
    3. Pick Stāv., choose lietota; pick Cena, submit maximum 300: the prompt
       shows both lines. Stāv. first: the select still shows Cena, and Discord
       may send nothing when it is picked again (agent_docs/discord_client.md).
    4. Press Start: the started text names both filters, the channel message's
       first line too; the CSV's source_id column equals the row ids of the
       saved filtered page, in order (every detail page is the one saved
       detail page, so prices in the CSV prove nothing).
    5. ss.lv saw the plain list (form), the plain list again (field names),
       GET filter/, POST, GET filter/, then the detail pages. The POST had all
       eight field names. Only filter/ requests carried a cookie: the session
       cookie from the POST on, both session cookies on the last GET.
    6. With ss.lv serving the unfiltered page for filter/, the same filters
       give a channel message with products 0, one `filter did not apply`
       error line and no file.
    7. /scrape search:rtx 3060: no prompt, the started text names the search;
       ss.lv saw the site-wide search URL and no cookie. The rows come from
       three categories, so the CSV has the common columns only.
    8. /scrape url:<video> search:3060: ss.lv saw the category's search URL;
       the CSV is named sslv-video-... and has the video card columns.
    9. /scrape with neither option: refused, ss.lv untouched.
    """
    app.sslv.serve(url=LIST_URL, html=LIST_HTML)
    app.sslv.serve_filter(list_url=LIST_URL, html=FILTERED_HTML)
    app.sslv.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)
    app.sslv.serve(url=SITE_WIDE_SEARCH_URL, html=SEARCH_HTML)
    app.sslv.serve(url=CATEGORY_SEARCH_URL, html=LIST_HTML)

    async with app.step(
        "1. the prompt lists no filters and offers the category's fields"
    ):
        prompt = await run_scrape(app=app, url=LIST_URL)
        assert prompt.content == NO_FILTERS_PROMPT
        assert await prompt.options(placeholder=ADD_FILTER) == FIELD_LABELS

    async with app.step(
        "2. a maximum that is no number is refused, the prompt unchanged"
    ):
        await prompt.choose(placeholder=ADD_FILTER, option=PRICE)
        refused = await app.discord.submit_modal(values={MAXIMUM: "abc"})
        assert refused.ephemeral is True
        assert refused.content == "Cena: whole numbers only"
        assert await refused.text() == refused.content
        assert prompt.content == NO_FILTERS_PROMPT
        assert await prompt.options(placeholder=ADD_FILTER) == FIELD_LABELS

    async with app.step("3. Stāv. lietota and Cena max 300 show in the prompt"):
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        assert prompt.content == FILTERED_PROMPT
        _, *filter_lines = (await prompt.text()).splitlines()
        assert filter_lines == ["  Stāv.: lietota", "  Cena: max 300"]

    async with app.step("4. Start: started text, channel message and CSV are filtered"):
        await click_to_redraw(app=app, message=prompt, label=START_LABEL)
        assert prompt.content == (
            f"Scrape started: <{LIST_URL}>, filters {FILTER_LINES}{STARTED_TAIL}"
        )
        message = await app.discord.next_channel_message()
        first_line = message.content.splitlines()[0]
        assert first_line.startswith(
            f"Scrape finished: {LIST_URL} | filters {FILTER_LINES} | pages 1 |"
        ), first_line
        [filename] = message.files
        assert VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert [row["source_id"] for row in csv_rows(message=message)] == [
            ad.source_id for ad in FILTERED_ADS
        ]
        await app.wait_for_scans_to_end()

    async with app.step(
        "5. ss.lv saw the form, the filter session, then the detail pages"
    ):
        assert [
            (request.method, str(request.url)) for request in app.sslv.requests
        ] == [
            ("GET", LIST_URL),
            ("GET", LIST_URL),
            ("GET", FILTER_URL),
            ("POST", FILTER_URL),
            ("GET", FILTER_URL),
            *(("GET", ad.url) for ad in FILTERED_ADS),
        ]
        [posted] = app.sslv.filter_posts
        assert set(posted) == FILTER_FIELD_NAMES
        assert (posted["topt[8][max]"], posted["opt[352]"]) == ("300", "6752")
        assert [
            set(request_cookies(request=request))
            for request in app.sslv.requests
            if str(request.url) == FILTER_URL
        ] == [
            set(),
            {SESSION_COOKIE_NAME},
            {SESSION_COOKIE_NAME, FILTER_SID_COOKIE_NAME},
        ]
        for request in app.sslv.requests:
            if str(request.url) != FILTER_URL:
                assert "cookie" not in request.headers, request.url

    async with app.step("6. a filter ss.lv did not apply fails the scan, no file"):
        app.sslv.serve_filter(list_url=LIST_URL, html=LIST_HTML)
        prompt = await run_scrape(app=app, url=LIST_URL)
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        await click_to_redraw(app=app, message=prompt, label=START_LABEL)
        message = await app.discord.next_channel_message()
        _, *error_lines = message.content.splitlines()
        assert "| products 0 |" in message.content, message.content
        assert len(error_lines) == 1, error_lines
        assert error_lines[0].startswith("- SslvError: filter did not apply"), (
            error_lines
        )
        assert message.files == {}
        await app.wait_for_scans_to_end()

    async with app.step(
        "7. a site-wide search starts at once, without filters or cookies"
    ):
        requests_before = len(app.sslv.requests)
        started_message = await run_scrape(app=app, search="rtx 3060")
        assert started_message.content == (
            f"Scrape started: <{SITE_WIDE_SEARCH_URL}>, search rtx 3060{STARTED_TAIL}"
        )
        assert not await started_message.has_components()
        message = await app.discord.next_channel_message()
        [filename] = message.files
        assert SEARCH_CSV_FILENAME.fullmatch(filename), filename
        assert csv_header(message=message) == COMMON_COLUMNS
        categories = {row["category_path"] for row in csv_rows(message=message)}
        assert len(categories) == 3, categories
        await app.wait_for_scans_to_end()
        searched = app.sslv.requests[requests_before:]
        assert str(searched[0].url) == SITE_WIDE_SEARCH_URL
        for request in searched[1:]:
            assert str(request.url).startswith(DETAIL_URL_PREFIX), request.url
        for request in searched:
            assert "cookie" not in request.headers, request.url

    async with app.step("8. a search inside the category reads its search-result list"):
        requests_before = len(app.sslv.requests)
        started_message = await run_scrape(app=app, url=LIST_URL, search="3060")
        assert started_message.content.startswith(
            f"Scrape started: <{CATEGORY_SEARCH_URL}>, search 3060, "
        ), started_message.content
        message = await app.discord.next_channel_message()
        [filename] = message.files
        assert VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert csv_header(message=message) == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        await app.wait_for_scans_to_end()
        assert str(app.sslv.requests[requests_before].url) == CATEGORY_SEARCH_URL

    async with app.step("9. neither url nor search is refused without touching ss.lv"):
        requests_before = len(app.sslv.requests)
        refusal = await run_scrape(app=app)
        assert refusal.content == (
            "Cannot scrape that: give a url, search words or both"
        )
        assert await refusal.text() == refusal.content
        assert len(app.sslv.requests) == requests_before
