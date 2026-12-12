import re

from scenarios.harness import BotMessage, ScenarioApp, step
from scenarios.harness.driver import (
    MESSAGE_REPLY,
    STRING_SELECT,
    components_of_type,
)
from scenarios.harness.fake_sslv import (
    FILTER_SEGMENT,
    SESSION_COOKIE_NAME,
    request_cookies,
)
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
    fixture_list_rows,
    read_fixture,
)

FILTER_URL = LIST_URL + FILTER_SEGMENT
FILTERED_HTML = read_fixture("video_list_filtered.html")
FILTERED_ADS, _ = fixture_list_rows(html=FILTERED_HTML)
SEARCH_HTML = read_fixture("search_list.html")
SITE_WIDE_SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
CATEGORY_SEARCH_URL = (
    "https://www.ss.lv/lv/electronics/computers/completing-pc/video"
    "/search-result/sell/?q=3060"
)
ADD_FILTER = "Add filter"
PRICE = "Cena"
CONDITION = "Stāv."
USED = "lietota"
FIELD_LABELS = ["Cena", "Marka", "Modelis", "Apjoms, Mb", "Slots", "Stāv."]
FILTER_LINES = "Cena: max 300, Stāv.: lietota"
FILTERED_PROMPT = (
    f"Filters for <{LIST_URL}>, 1 page(s)\n  Cena: max 300\n  Stāv.: lietota"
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
SEARCH_CSV_FILENAME = re.compile(r"sslv-search-\d{8}-\d{6}\.csv")


def select_options(*, message: BotMessage, placeholder: str) -> list[str]:
    [select] = [
        select
        for select in components_of_type(
            rows=message.components, component_type=STRING_SELECT
        )
        if select.get("placeholder") == placeholder
    ]
    return [option["label"] for option in select["options"]]


async def set_price_maximum(
    *, app: ScenarioApp, prompt: BotMessage, maximum: str
) -> BotMessage:
    """Pick Cena and submit only a maximum; the prompt as the reply redrew it."""
    modal = await app.discord.choose(
        message=prompt, placeholder=ADD_FILTER, value=PRICE
    )
    reply = await app.discord.submit_modal(
        message=prompt, modal=modal, values=["", maximum]
    )
    return app.discord.message_from(reply=reply, previous=prompt)


async def add_price_and_condition(
    *, app: ScenarioApp, prompt: BotMessage
) -> BotMessage:
    """Cena max 300 and Stāv. lietota; the prompt as last redrawn."""
    prompt = await set_price_maximum(app=app, prompt=prompt, maximum="300")
    picker_reply = await app.discord.choose(
        message=prompt, placeholder=ADD_FILTER, value=CONDITION
    )
    picker = app.discord.message_from(reply=picker_reply, previous=prompt)
    chosen = await app.discord.choose(message=picker, placeholder=CONDITION, value=USED)
    return app.discord.message_from(reply=chosen, previous=picker)


async def test_scrape_with_filters_and_search(app: ScenarioApp) -> None:
    """
    1. /scrape url:<video>: the prompt lists no filters; "Add filter" offers
       Cena, Marka, Modelis, "Apjoms, Mb", Slots, Stāv.
    2. Pick Cena, submit maximum `abc`: a short refusal, the prompt unchanged.
    3. Pick Cena, submit maximum 300; pick Stāv., choose lietota: the prompt
       shows both lines.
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

    with step("1. the prompt lists no filters and offers the category's fields"):
        prompt = await invoke_scrape(app=app, url=LIST_URL)
        assert prompt.content == NO_FILTERS_PROMPT
        assert select_options(message=prompt, placeholder=ADD_FILTER) == FIELD_LABELS

    with step("2. a maximum that is no number is refused, the prompt unchanged"):
        modal = await app.discord.choose(
            message=prompt, placeholder=ADD_FILTER, value=PRICE
        )
        refused = await app.discord.submit_modal(
            message=prompt, modal=modal, values=["", "abc"]
        )
        assert (refused.type, refused.ephemeral) == (MESSAGE_REPLY, True)
        assert refused.content == "Cena: whole numbers only"

    with step("3. Cena max 300 and Stāv. lietota show in the prompt"):
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        assert prompt.content == FILTERED_PROMPT

    with step("4. Start: started text, channel message and CSV are filtered"):
        started = await app.discord.click(message=prompt, label=START_LABEL)
        assert started.content == (
            f"Scrape started: <{LIST_URL}>, filters {FILTER_LINES}{STARTED_TAIL}"
        )
        message = await app.discord.wait_for_channel_message()
        first_line = message.content.splitlines()[0]
        assert first_line.startswith(
            f"Scrape finished: {LIST_URL} | filters {FILTER_LINES} | pages 1 |"
        ), first_line
        [filename] = message.files
        assert VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert [row["source_id"] for row in csv_rows(message=message)] == [
            ad.source_id for ad in FILTERED_ADS
        ]
        await app.wait_for_scrape_to_end()

    with step("5. ss.lv saw the form, the filter session, then the detail pages"):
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

    with step("6. a filter ss.lv did not apply fails the scan, no file"):
        app.sslv.serve_filter(list_url=LIST_URL, html=LIST_HTML)
        prompt = await invoke_scrape(app=app, url=LIST_URL)
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        await app.discord.click(message=prompt, label=START_LABEL)
        message = await app.discord.wait_for_channel_message()
        _, *error_lines = message.content.splitlines()
        assert "| products 0 |" in message.content, message.content
        assert len(error_lines) == 1, error_lines
        assert error_lines[0].startswith("- SslvError: filter did not apply"), (
            error_lines
        )
        assert message.files == {}
        await app.wait_for_scrape_to_end()

    with step("7. a site-wide search starts at once, without filters or cookies"):
        requests_before = len(app.sslv.requests)
        started_message = await invoke_scrape(app=app, search="rtx 3060")
        assert started_message.content == (
            f"Scrape started: <{SITE_WIDE_SEARCH_URL}>, search rtx 3060{STARTED_TAIL}"
        )
        assert started_message.components == []
        message = await app.discord.wait_for_channel_message()
        [filename] = message.files
        assert SEARCH_CSV_FILENAME.fullmatch(filename), filename
        assert csv_header(message=message) == COMMON_COLUMNS
        categories = {row["category_path"] for row in csv_rows(message=message)}
        assert len(categories) == 3, categories
        await app.wait_for_scrape_to_end()
        searched = app.sslv.requests[requests_before:]
        assert str(searched[0].url) == SITE_WIDE_SEARCH_URL
        for request in searched[1:]:
            assert str(request.url).startswith(DETAIL_URL_PREFIX), request.url
        for request in searched:
            assert "cookie" not in request.headers, request.url

    with step("8. a search inside the category reads its search-result list"):
        requests_before = len(app.sslv.requests)
        started_message = await invoke_scrape(app=app, url=LIST_URL, search="3060")
        assert started_message.content.startswith(
            f"Scrape started: <{CATEGORY_SEARCH_URL}>, search 3060, "
        ), started_message.content
        message = await app.discord.wait_for_channel_message()
        [filename] = message.files
        assert VIDEO_CSV_FILENAME.fullmatch(filename), filename
        assert csv_header(message=message) == COMMON_COLUMNS + VIDEO_CARD_COLUMNS
        await app.wait_for_scrape_to_end()
        assert str(app.sslv.requests[requests_before].url) == CATEGORY_SEARCH_URL

    with step("9. neither url nor search is refused without touching ss.lv"):
        requests_before = len(app.sslv.requests)
        refusal = await invoke_scrape(app=app)
        assert refusal.content == (
            "Cannot scrape that: give a url, search words or both"
        )
        assert len(app.sslv.requests) == requests_before
