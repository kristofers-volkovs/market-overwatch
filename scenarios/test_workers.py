import asyncio
import re
from urllib.parse import quote_plus

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.discord.rules import SEND_MESSAGE
from scenarios.harness.filter_prompt import add_price_and_condition
from scenarios.harness.overwatch_command import ADD_LABEL, run_overwatch_add
from scenarios.harness.redraw import click_to_redraw
from scenarios.harness.scrape_command import run_scrape
from scenarios.harness.sslv_pages import (
    FILTERED_ADS,
    LIST_URL,
    SEARCH_HTML,
    serve_filtered_video_category,
)

AD_COUNT = len(FILTERED_ADS)
FAILING_AD, HELD_AD = FILTERED_ADS[1:3]
SEARCHES = ["rtx 3060", "rtx 3070", "rtx 3080", "rtx 3090", "rx 6800"]
CATEGORY_HEADING = f"### [Video card]({LIST_URL})"
SHORT_ID = re.compile(r"`([0-9a-f]{8})`")


async def run_workers(*, app: ScenarioApp, subcommand: str) -> ShownMessage:
    reply = await app.owner.command(f"workers {subcommand}")
    assert (reply.callback_type, reply.ephemeral) == (SEND_MESSAGE, True)
    return reply


def scan_texts(message: ShownMessage) -> list[str]:
    return [shown for shown in message.texts if shown.startswith("### ")]


async def test_workers(app: ScenarioApp) -> None:
    """
    1. A filtered category is watched, one of its ads failing; its scan stops at
       the third ad. A /scrape and four watched searches are asked for beside it.
    2. /workers running: the category at its third ad with 1 error, two more
       running, two waiting; the sixth on page 2.
    3. The errors button sends the list of errors in a message of its own.
    4. View: the error in full in its place, with its trace.
    5. Back: the list again; Back again: the message is gone.
    6. ss.lv goes on; Refresh: no scan runs any more.
    7. /workers history: the finished scans, five a page; the category's still
       opens its error.
    """
    serve_filtered_video_category(app.sslv)
    app.sslv.fail(url=FAILING_AD.url, status_code=404)
    held_page = app.sslv.hold(url=HELD_AD.url)
    for search in SEARCHES:
        app.sslv.serve(
            url=f"https://www.ss.lv/lv/search-result/sell/?q={quote_plus(search)}",
            html=SEARCH_HTML,
        )

    async with app.step("1. six scans are asked for, one stops at its third ad"):
        prompt = await run_overwatch_add(app=app, url=LIST_URL)
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        await click_to_redraw(message=prompt, label=ADD_LABEL)
        await asyncio.wait_for(held_page.requested.wait(), timeout=5)
        scraped, *watched = SEARCHES
        await run_scrape(app=app, search=scraped)
        for search in watched:
            await app.owner.command("overwatch add", search=search)

    async with app.step("2. /workers running shows what each scan is doing"):
        running = await run_workers(app=app, subcommand="running")
        category, scrape, second_search, *waiting = scan_texts(running)
        assert category.startswith(CATEGORY_HEADING)
        assert f"**Deep scan** · fetching details 3/{AD_COUNT} · " in category
        assert category.endswith("-# Pages 1/1 · New 1 · Seen 0 · Snapshots 1")
        assert "**/scrape** · opening the list · " in scrape
        assert "**Deep scan** · opening the list · " in second_search
        assert all(shown.endswith("**Deep scan** · queued") for shown in waiting)
        assert len(waiting) == 2
        assert running.texts[-1] == "Page 1 of 2"
        await click_to_redraw(message=running, label="Next ▶")
        [last] = scan_texts(running)
        assert "`rx 6800`" in last
        await click_to_redraw(message=running, label="◀ Previous")

    async with app.step("3. the errors button lists the errors of its scan"):
        errors = await running.click(label="1 error", below="Video card")
        assert errors.id != running.id
        assert errors.ephemeral
        heading, error_text = errors.texts
        assert heading == "## Errors of the scan"
        assert error_text.startswith("**SslvError** · `")
        assert "HTTP 404" in error_text
        [short_id] = SHORT_ID.findall(error_text)

    async with app.step("4. View shows the error in full, with its trace"):
        listed = errors.texts
        await click_to_redraw(message=errors, label="View")
        details, trace = errors.texts
        assert details.startswith("## SslvError\n")
        assert f"`{short_id}-" in details
        assert "while fetching an ad | url=" in trace
        assert "Traceback (most recent call last)" in trace

    async with app.step("5. Back, and Back again: the message is gone"):
        await click_to_redraw(message=errors, label="Back")
        assert errors.texts == listed
        await errors.click(label="Back")
        await errors.wait_until_deleted()
        assert len(scan_texts(running)) == 5

    async with app.step("6. after the scans, Refresh says that none is running"):
        held_page.release()
        await app.wait_for_scans_to_end()
        await click_to_redraw(message=running, label="Refresh")
        assert running.texts == ["No scan is running or waiting."]

    async with app.step("7. /workers history lists them, with their errors"):
        history = await run_workers(app=app, subcommand="history")
        finished = scan_texts(history)
        assert len(finished) == 5
        assert all(" · finished · <t:" in shown for shown in finished)
        async with app.session_factory() as session:
            statuses = await session.scalars(text("SELECT status FROM scans"))
            assert list(statuses) == ["finished"] * 6
        if not any(shown.startswith(CATEGORY_HEADING) for shown in finished):
            await click_to_redraw(message=history, label="Next ▶")
        errors = await history.click(label="1 error", below="Video card")
        assert f"`{short_id}`" in errors.texts[1]
