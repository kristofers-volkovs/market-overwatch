from urllib.parse import quote_plus

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.filter_prompt import FILTER_SUMMARY, add_price_and_condition
from scenarios.harness.overwatch_command import (
    ADD_LABEL,
    run_overwatch_add,
    run_overwatch_list,
)
from scenarios.harness.redraw import click_to_redraw
from scenarios.harness.sslv_pages import (
    LIST_URL,
    SEARCH_HTML,
    serve_filtered_video_category,
)

SEARCHES = ["rtx 3060", "rtx 3070", "rtx 3080", "rtx 3090", "rx 6800"]


def target_texts(listing: ShownMessage) -> list[str]:
    return [shown for shown in listing.texts if shown.startswith("### ")]


async def test_overwatch_list_of_many(app: ScenarioApp) -> None:
    """
    1. A filtered category and five searches are watched.
    2. /overwatch list: the first five, oldest first, each with its own three
       buttons, page 1 of 2.
    3. The scan icon below the third target scans that one.
    4. Next: the sixth target alone, page 2 of 2.
    5. The stop icon below it, confirmed: page 1 again, without a second page.
    """
    serve_filtered_video_category(app.sslv)
    for search in SEARCHES:
        app.sslv.serve(
            url=f"https://www.ss.lv/lv/search-result/sell/?q={quote_plus(search)}",
            html=SEARCH_HTML,
        )

    async with app.step("1. a filtered category and five searches are watched"):
        prompt = await run_overwatch_add(app=app, url=LIST_URL)
        prompt = await add_price_and_condition(app=app, prompt=prompt)
        await click_to_redraw(message=prompt, label=ADD_LABEL)
        for search in SEARCHES:
            await app.owner.command("overwatch add", search=search)
        await app.wait_for_scans_to_end()

    async with app.step("2. the list shows five targets, each with its buttons"):
        listing = await run_overwatch_list(app=app)
        first, *searches = target_texts(listing)
        assert first.startswith(f"### [Video card]({LIST_URL})\n")
        assert f"**Filters:** {FILTER_SUMMARY}\n" in first
        assert [search_text.partition("]")[0] for search_text in searches] == [
            f"### “{search}” in [all of ss.lv" for search in SEARCHES[:4]
        ]
        first_page_texts = listing.texts
        labels = [button.label for button in await listing.buttons()]
        assert labels == [
            *["CSV", "🔄", "🗑️"] * 5,
            "◀ Previous",
            "Next ▶",
        ]
        assert "Page 1 of 2" in await listing.text()

    async with app.step("3. the scan icon below the third target scans that one"):
        queued = await listing.click(label="🔄", below=SEARCHES[1])
        assert queued.content == f"Scan of **“{SEARCHES[1]}” in all of ss.lv** queued."
        await app.wait_for_scans_to_end()
        async with app.session_factory() as session:
            scanned_search = await session.scalar(
                text(
                    "SELECT search FROM overwatch_targets"
                    " JOIN scans ON scans.target_id = overwatch_targets.id"
                    " ORDER BY scans.id DESC LIMIT 1"
                )
            )
        assert scanned_search == SEARCHES[1]

    async with app.step("4. Next shows the sixth target alone"):
        await click_to_redraw(message=listing, label="Next ▶")
        [last] = target_texts(listing)
        assert SEARCHES[4] in last
        assert "Page 2 of 2" in await listing.text()

    async with app.step("5. without it there is one page and no page buttons"):
        await click_to_redraw(message=listing, label="🗑️")
        await click_to_redraw(message=listing, label="Stop watching")
        *first_targets, _explanation, _page_number = first_page_texts
        # The third target was scanned again, so only its last scan may differ.
        assert [shown.splitlines()[0] for shown in target_texts(listing)] == [
            shown.splitlines()[0] for shown in first_targets[1:]
        ]
        assert [button.label for button in await listing.buttons()] == [
            *["CSV", "🔄", "🗑️"] * 5
        ]
        async with app.session_factory() as session:
            removed_searches = await session.scalars(
                text("SELECT search FROM overwatch_targets WHERE is_deleted")
            )
            assert removed_searches.all() == [SEARCHES[4]]
